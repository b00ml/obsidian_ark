---
tags: [学习, 编程]
---
# Go 并发

goroutine 由 Go 运行时调度，不是操作系统线程。
channel 是通信方式，「不要通过共享内存来通信」是它的设计取向。

context 负责取消与超时传播，跨 goroutine 的取消要靠它，不能靠全局变量。
