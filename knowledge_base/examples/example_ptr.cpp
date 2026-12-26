// 示例：指针与引用的基本用法（对应 notes/01-指针与引用.md）
// 编译运行（需安装 g++）：g++ example_ptr.cpp -std=c++17 -o example_ptr && ./example_ptr
#include <iostream>

void swap_by_pointer(int* a, int* b) {
    if (a == nullptr || b == nullptr) return;
    int tmp = *a;
    *a = *b;
    *b = tmp;
}

void swap_by_reference(int& a, int& b) {
    int tmp = a;
    a = b;
    b = tmp;
}

int main() {
    int x = 10;
    int y = 20;
    int* p = &x;   // 指针保存 x 的地址
    int& r = x;    // 引用是 x 的别名

    std::cout << "初始: x=" << x << ", y=" << y << std::endl;
    std::cout << "p 指向的值=" << *p << ", r 的值=" << r << std::endl;

    r = 30;        // 修改引用即修改 x
    std::cout << "r = 30 后: x=" << x << std::endl;

    swap_by_pointer(&x, &y);
    std::cout << "指针交换后: x=" << x << ", y=" << y << std::endl;

    swap_by_reference(x, y);
    std::cout << "引用交换后: x=" << x << ", y=" << y << std::endl;

    p = &y;        // 指针可以改指向；引用不能改绑定
    std::cout << "p 改指向 y: *p=" << *p << ", &x=" << &x << ", &r=" << &r << std::endl;
    return 0;
}
