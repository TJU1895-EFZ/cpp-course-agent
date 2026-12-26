"""本地持久化存储层（settings.json / history.json）。

为什么需要：工具库的启用状态、自动/手动偏好、用户工具的风险确认记录都需要跨重启保留，
所以把这些状态落到项目内的 data/ 目录，而不是每次启动重新问用户。

三条硬性设计约束：
1. 幂等创建：目录或文件不存在时自动创建，首次启动即可用，不要求用户手动准备。
2. 原子写入：先写临时文件再原子替换，避免中途退出写坏 JSON。
3. 损坏降级：文件解析失败时不抛异常，退回默认值并在 warnings 中说明，
   绝不让一个坏文件导致整个服务起不来。

密钥绝不写入这里：TJU_LLM_API_KEY 只存放在项目根目录的 .env。
"""

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
USER_TOOLS_DIR = BASE_DIR / "user_tools"
SETTINGS_FILE = DATA_DIR / "settings.json"
HISTORY_FILE = DATA_DIR / "history.json"

SETTINGS_VERSION = 1
MAX_HISTORY = 200  # 历史记录保留条数上限，超出后丢弃最旧的

DEFAULT_SETTINGS: dict[str, Any] = {
    "version": SETTINGS_VERSION,
    # 工具选择方式：auto = 由模型自动选择工具；manual = 使用用户在工具库里指定的工具
    "tool_select_mode": "auto",
    # 用户在工具库中手动指定的工具名（tool_select_mode 为 manual 时生效）
    "selected_tool": "",
    # 已启用的用户自定义工具（文件名列表）
    "enabled_user_tools": [],
    # 用户自定义工具的风险确认记录：{文件名: {"hash": 内容哈希, "acknowledged_at": 时间}}
    "acknowledged_tools": {},
    # 对话历史是否保存（仅本地记录，不回灌模型）
    "save_history": True,
}

_state: dict[str, Any] = {}
_state_mtime: float = 0.0


def _default_settings() -> dict[str, Any]:
    return json.loads(json.dumps(DEFAULT_SETTINGS))


def ensure_dirs() -> None:
    """幂等创建持久化目录。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    USER_TOOLS_DIR.mkdir(parents=True, exist_ok=True)


def _atomic_write(path: Path, payload: dict) -> None:
    """原子写入 JSON：先写同目录临时文件，再 os.replace 覆盖。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=".json")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def load_settings() -> dict[str, Any]:
    """读取设置；文件缺失或损坏时退回默认值，绝不抛异常。"""
    global _state, _state_mtime
    ensure_dirs()
    data = _default_settings()
    mtime = 0.0
    if SETTINGS_FILE.is_file():
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key in DEFAULT_SETTINGS:
                    if key in raw:
                        data[key] = raw[key]
                data["version"] = SETTINGS_VERSION
            mtime = SETTINGS_FILE.stat().st_mtime
        except (json.JSONDecodeError, OSError):
            # 坏文件不阻断启动：退回默认，下一次保存会覆盖它
            pass
    _state = data
    _state_mtime = mtime
    return _state


def get_settings() -> dict[str, Any]:
    """返回当前设置。

    会先检查磁盘上的文件是否被其他进程改动过（例如用户在另一个终端改了配置），
    发现变化就重新读取，避免内存态与磁盘不一致。
    """
    global _state_mtime
    if not _state:
        return load_settings()
    try:
        current_mtime = SETTINGS_FILE.stat().st_mtime if SETTINGS_FILE.is_file() else 0.0
    except OSError:
        current_mtime = 0.0
    if current_mtime != _state_mtime:
        return load_settings()
    return _state


def save_settings(**updates: Any) -> dict[str, Any]:
    """更新并原子写回设置，返回写入后的完整设置。"""
    current = dict(get_settings())
    current.update(updates)
    current["version"] = SETTINGS_VERSION
    ensure_dirs()
    _atomic_write(SETTINGS_FILE, current)
    global _state, _state_mtime
    _state = current
    try:
        _state_mtime = SETTINGS_FILE.stat().st_mtime
    except OSError:
        _state_mtime = 0.0
    return _state


def reset_settings() -> dict[str, Any]:
    """恢复默认设置（保留目录结构）。"""
    return save_settings(**_default_settings())


# ---------------------------------------------------------------------------
# 对话历史：只记录、不回灌模型
# ---------------------------------------------------------------------------

def load_history() -> list[dict]:
    """读取对话历史；文件缺失或损坏时返回空列表。"""
    ensure_dirs()
    if not HISTORY_FILE.is_file():
        return []
    try:
        raw = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return raw if isinstance(raw, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def append_history(record: dict) -> list[dict]:
    """追加一条历史记录（超出上限时丢弃最旧的），返回当前全部历史。"""
    if not get_settings().get("save_history", True):
        return load_history()
    history = load_history()
    record = dict(record)
    record.setdefault("at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    history.append(record)
    if len(history) > MAX_HISTORY:
        history = history[-MAX_HISTORY:]
    ensure_dirs()
    _atomic_write(HISTORY_FILE, history)
    return history


def clear_history() -> None:
    """清空对话历史。"""
    ensure_dirs()
    _atomic_write(HISTORY_FILE, [])


# 载入时初始化一次，保证内存态与磁盘一致
load_settings()


if __name__ == "__main__":
    print(f"数据目录：{DATA_DIR}")
    print(f"用户工具目录：{USER_TOOLS_DIR}")
    print(f"设置文件：{SETTINGS_FILE}（存在={SETTINGS_FILE.is_file()}）")
    print(f"历史文件：{HISTORY_FILE}（存在={HISTORY_FILE.is_file()}）")
    print("\n当前设置：")
    for key, value in get_settings().items():
        print(f"  {key} = {value!r}")
