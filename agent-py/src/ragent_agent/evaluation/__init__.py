"""评测：同一批问题分别用普通 RAG、普通工具循环和任务自主回答，看自主探索带来多少收益、多花多少成本。

    uv run python -m ragent_agent.evaluation cases.jsonl --modes rag,react,task --out result
    uv run python -m ragent_agent.evaluation cases.jsonl --quick            只看检索，一分钟内
    uv run python -m ragent_agent.evaluation cases.jsonl --faults none,model  故意出错
    uv run python -m ragent_agent.evaluation.compare 旧结果 --with 新结果     成对比较

题目有两种：手写的请模型评判，evals/generate.py 生成的按文字判分。
看的是行为和结果，不看调了多少次工具。用例格式见 cases.py，指标含义见 metrics.py。
"""
