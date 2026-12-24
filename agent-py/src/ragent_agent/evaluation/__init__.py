"""评测：同一批问题分别用普通 RAG、普通工具循环和任务自主回答，看自主探索带来多少收益、多花多少成本。

    uv run python -m ragent_agent.evaluation cases.jsonl --modes rag,react,task --out result

看的是行为和结果，不看调了多少次工具。用例格式见 cases.py，指标含义见 metrics.py。
"""
