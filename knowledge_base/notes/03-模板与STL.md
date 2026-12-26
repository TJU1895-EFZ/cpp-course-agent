# 模板与 STL

## 函数模板与类模板
模板（template）是 C++ 泛型编程的基础，让同一份代码能适用于多种数据类型。函数模板形如 `template <typename T> T max_value(T a, T b)`，编译器在调用时根据实参自动推导 `T` 并生成对应版本（称为实例化）。类模板形如 `template <typename T> class Stack`，容器需要显式指定类型，例如 `Stack<int>`。

模板定义在头文件中通常要连同实现一起写出，因为编译器必须在编译期看到完整定义才能实例化。模板代码出错时报错信息往往较长，建议先在小例子上验证类型要求。

## STL 常用容器与迭代器
STL（Standard Template Library，标准模板库）提供了常用数据结构与算法：
- `std::vector<T>`：动态数组，尾部增删快，随机访问快，是最常用的顺序容器。
- `std::string`：可变长字符串，支持拼接、查找、子串等操作。
- `std::map<K, V>` / `std::unordered_map<K, V>`：键值对映射，前者按 key 有序（红黑树），后者平均 O(1) 查找（哈希表）。
- `std::set<T>`：有序不重复集合。

迭代器（iterator）是遍历容器的统一接口，类似「指向元素的指针」，用 `begin()` 和 `end()` 表示范围（注意 `end()` 指向最后一个元素之后，不能解引用）。范围 for 循环 `for (auto& x : vec)` 是遍历的推荐写法：需要修改元素用 `auto&`，只读用 `const auto&`。

## 常用算法与 <algorithm>
`<algorithm>` 提供 `std::sort`、`std::find`、`std::count`、`std::reverse` 等算法，它们都接收迭代器范围 `[first, last)`。例如 `std::sort(vec.begin(), vec.end())` 默认升序排序，可传入自定义比较函数改变排序规则。使用 `vector::push_back` 可能触发扩容导致原有迭代器失效，扩容后不要继续使用旧迭代器。

### 代码示例
```cpp
#include <algorithm>
#include <iostream>
#include <map>
#include <string>
#include <vector>

template <typename T>
T max_value(T a, T b) {
    return (a > b) ? a : b;
}

int main() {
    std::vector<int> nums{3, 1, 4, 1, 5};
    nums.push_back(9);
    std::sort(nums.begin(), nums.end());
    for (const auto& x : nums) std::cout << x << ' ';
    std::cout << "\nmax=" << max_value(10, 20) << std::endl;

    std::map<std::string, int> score{{"C++", 95}, {"Math", 88}};
    score["English"] = 90;
    for (const auto& [course, grade] : score) {
        std::cout << course << ": " << grade << std::endl;
    }
    return 0;
}
```
