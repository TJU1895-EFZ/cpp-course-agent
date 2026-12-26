# C++ 小测 2（继承、智能指针、异常与 STL）

## 一、问答题
1. 为什么用作基类的类通常要声明虚析构函数？若通过基类指针 `delete` 派生类对象而基类析构不是虚函数，会发生什么？
2. `std::unique_ptr` 与 `std::shared_ptr` 在所有权上有何区别？什么情况下会出现循环引用，如何解决？
3. `std::vector` 在中间插入元素或触发扩容后，为什么不能继续使用此前保存的迭代器？

## 二、判断题（说明理由）
1. 构造函数可以声明为 `virtual`。
2. `catch (const std::runtime_error& e)` 应写在 `catch (const std::exception& e)` 之前。
3. 对 `std::unique_ptr::get()` 返回的裸指针调用 `delete` 是安全的。

## 三、编程题
实现一个抽象基类 `Shape`，包含纯虚函数 `double area() const` 与虚析构函数；再实现 `Rectangle`（长、宽）和 `Circle`（半径）两个派生类，并用 `std::vector<std::unique_ptr<Shape>>` 存放多个图形，计算面积总和。

## 参考答案要点
- 问答 1：通过基类指针释放派生类对象时需要动态绑定到派生类析构，否则派生类析构不被调用，派生类成员资源泄漏。
- 问答 2：`unique_ptr` 独占且不可拷贝、`shared_ptr` 共享并引用计数；两个 `shared_ptr` 互相持有导致计数不为 0，将一侧改为 `weak_ptr`。
- 问答 3：连续内存可能重新分配或元素移动，旧迭代器失效；`erase` 应使用返回值更新迭代器。
- 判断：1 错；2 对（派生类先捕获）；3 错（会造成双重释放）。
- 编程：基类纯虚函数 + 虚析构，派生类 `override area()`，容器用 `make_unique` 构造元素，遍历累加 `area()`。
