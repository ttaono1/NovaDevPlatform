"""
UI 自动化多端测试模块。

包含这个能力专属的东西：Agent 注册/调度、任务队列、执行器插件、Worker 回调路由、
截图清理。不包含跟接口测试共用的东西——TestScenario/TestStep 模型本体、
StepConfigUnion 多态校验、runners.py 的调度器工厂函数、router.py/scheduler.py
这些全局注册点，这些仍然留在原来的位置，见各自文件里的说明。
"""
