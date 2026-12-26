"""阶段 0：最小连通性测试。
作用：只做一件事——用 .env 里的配置调用一次校内大模型，确认网络、密钥和 base_url 都对。
运行：python test_llm.py
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

# load_dotenv 会把项目目录下的 .env 中的键值加载到环境变量 os.environ
# 用 __file__ 定位，保证在任意目录执行本脚本都能找到 .env
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

base_url = os.getenv("TJU_LLM_BASE_URL", "").strip()
api_key = os.getenv("TJU_LLM_API_KEY", "").strip()
model = os.getenv("TJU_LLM_MODEL", "tju-llm").strip()

if not base_url or not api_key or "{{" in api_key or "{{" in base_url:
    print("配置还没填好：请先复制 .env.example 为 .env，并填写真实的 TJU_LLM_BASE_URL 和 TJU_LLM_API_KEY。")
    raise SystemExit(1)

# ChatOpenAI 是 LangChain 对 OpenAI Chat Completions 协议的封装；
# 校内服务兼容该协议，所以换个 base_url 和 api_key 就能直接接入。
llm = ChatOpenAI(
    model=model,
    api_key=api_key,
    base_url=base_url,
    temperature=0.2,
    timeout=60,
)

print(f"正在请求模型：{model} @ {base_url}")
try:
    reply = llm.invoke("你好，请用一句话介绍自己，并说明你现在能帮学生做什么。")
    print("\n模型回复：")
    print(reply.content)
    print("\n[通过] 模型连通正常。")
except Exception as exc:
    print("\n[未通过] 调用失败，常见原因与排查顺序：")
    print("  1. 检查 .env 中 TJU_LLM_API_KEY 是否正确、前后是否有多余空格；")
    print("  2. 检查 TJU_LLM_BASE_URL：若报 404，试着在末尾补 /v1；若仍不通，试着去掉 /v1；")
    print("  3. 确认当前电脑已连接校园网 / 校内 VPN；")
    print(f"  原始错误信息：{type(exc).__name__}: {exc}")
    raise SystemExit(1)
