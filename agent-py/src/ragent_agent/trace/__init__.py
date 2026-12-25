"""trace 模式：排查问题时打开，把运行的完整链路存下来，直接看出错在哪一步。

平时关着。打开不用重启，到时间自动关，各实例都生效：

    python -m ragent_agent.trace on --user 用户ID --minutes 30     不写 --user 就是所有人
    python -m ragent_agent.trace list                             最近的运行和自动发现的问题
    python -m ragent_agent.trace show 任务ID                       一次运行的每一步
    python -m ragent_agent.trace why 任务ID "正确答案在资料里的原话"    这句话丢在哪一步
    python -m ragent_agent.trace off

任务 ID 也可以换成提问的消息 ID 或会话 ID。

- recorder.py 收集链路，和 Langfuse 用同一套埋点，见 tracing.py
- checks.py   通用的检查规则和定位方法，只认环节的进出，不认识具体的工具
- store.py    开关和存取
"""
