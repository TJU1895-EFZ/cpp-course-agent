# 智能指针与 RAII

## RAII：用对象管资源

**RAII（Resource Acquisition Is Initialization，资源获取即初始化）**：把资源（堆内存、文件句柄、锁等）绑定到局部对象的生命周期上——对象构造时获取资源，析构时自动释放。这样即使提前 `return` 或抛出异常，资源也不会泄漏。

智能指针就是 RAII 在动态内存上的实现，定义在 `<memory>`，能自动 `delete` 所管理对象。

## unique_ptr、shared_ptr 与 weak_ptr

| 智能指针 | 所有权 | 典型场景 |
| --- | --- | --- |
| `std::unique_ptr<T>` | 独占所有权，不可拷贝，可移动 | 一个所有者负责释放，替代裸 `new/delete` |
| `std::shared_ptr<T>` | 共享所有权，引用计数归零时释放 | 多个对象共同持有同一资源 |
| `std::weak_ptr<T>` | 观察 shared_ptr，不增加计数 | 打破循环引用、缓存观察 |

优先使用 `std::make_unique<T>(...)`（C++14 起）和 `std::make_shared<T>(...)`：异常更安全，且 `make_shared` 只分配一次内存。

**循环引用问题**：两个 `shared_ptr` 互相指向对方时，引用计数永远不为 0，造成泄漏；把其中一侧改成 `weak_ptr` 即可解决。

### 代码示例

```cpp
#include <memory>
#include <iostream>
using namespace std;

class Node {
public:
    int val = 0;
    weak_ptr<Node> next;   // 用 weak_ptr 打破环形引用
    ~Node() { cout << "Node destroyed\n"; }
};

int main() {
    auto p = make_unique<int>(42);
    cout << *p << endl;              // 42，离开作用域自动释放

    auto a = make_shared<Node>();
    auto b = make_shared<Node>();
    a->next = b;
    b->next = a;                     // 若为 shared_ptr 则无法释放
}
```

## 与裸指针配合及常见误区

- `get()` 返回内部裸指针，仅用于临时传给不接受智能指针的 C 接口，**不要**对它 `delete`。
- 不要用同一个裸地址分别初始化两个 `unique_ptr`（会双重释放）。
- 需要引用计数才用 `shared_ptr`，否则 `unique_ptr` 更轻量、语义更明确。
- `unique_ptr` 可通过 `std::move` 转移所有权，转移后原指针变为空。

### 代码示例

```cpp
unique_ptr<int> p1 = make_unique<int>(7);
unique_ptr<int> p2 = std::move(p1);   // 所有权转移给 p2
if (!p1) cout << "p1 已为空\n";
```
