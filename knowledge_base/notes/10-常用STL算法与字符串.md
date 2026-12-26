# 常用 STL 算法与字符串

## std::string 常用操作

`std::string` 是可变长字符串，自动管理内存，比 C 风格 `char*` 更安全。

- 拼接：`+` / `+=` / `append()`；比较：`==`、`<`；长度：`size()` / `length()`；空判断：`empty()`。
- 查找：`find("子串")` 返回下标，找不到返回 `std::string::npos`；替换：`replace(pos, len, str)`；截取：`substr(pos, len)`。
- 读整行含空格：`getline(cin, s)`。

### 代码示例

```cpp
#include <iostream>
#include <string>
using namespace std;

int main() {
    string s = "hello";
    s += " world";
    auto pos = s.find("world");
    if (pos != string::npos) cout << s.substr(pos) << endl;  // world
    cout << s.size() << endl;                                // 11
}
```

## 容器选型与迭代器

| 容器 | 特点 | 适合场景 |
| --- | --- | --- |
| `std::vector<T>` | 连续内存，随机访问快，尾部增删快 | 大多数顺序存储，首选 |
| `std::deque<T>` | 两端增删快 | 队列、滑动窗口 |
| `std::list<T>` | 双向链表，任意位置插入删除快 | 频繁在中间插删 |
| `std::set<T>` / `map<K,V>` | 红黑树，有序，查找 O(log n) | 需要有序与去重/键值映射 |
| `std::unordered_map<K,V>` | 哈希表，平均 O(1) | 只需快速按键查找 |

**迭代器失效**：`vector` 扩容或中间插删后，原有的迭代器/指针/引用可能失效，不要继续沿用；`erase` 会返回下一个有效迭代器。

### 代码示例

```cpp
vector<int> v{3, 1, 2};
for (auto it = v.begin(); it != v.end(); ) {
    if (*it % 2 == 1) it = v.erase(it);   // 用返回值更新迭代器
    else ++it;
}
```

## 常用算法与 lambda

`<algorithm>` 提供 `sort`、`find`、`reverse`、`copy`、`count`、`accumulate`（在 `<numeric>`）等算法，通常配合迭代器或范围使用。

**lambda** 是匿名函数，写法 `[捕获列表](参数列表) -> 返回类型 { 函数体 }`，常用于给算法提供比较规则或回调。`[=]` 按值捕获外部变量，`[&]` 按引用捕获，`[]` 不捕获。

### 代码示例

```cpp
#include <algorithm>
#include <iostream>
#include <numeric>
#include <vector>
using namespace std;

int main() {
    vector<int> v{5, 2, 8, 1};
    sort(v.begin(), v.end(), [](int a, int b) { return a > b; }); // 降序
    auto it = find(v.begin(), v.end(), 8);
    int sum = accumulate(v.begin(), v.end(), 0);
    cout << (it != v.end()) << " " << sum << endl;   // 1 16
}
```
