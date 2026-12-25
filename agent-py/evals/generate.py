"""出题：按种子虚构一家公司的制度，写成文档，再从事实里算出题目和答案。

    python -m evals.generate 7 --out /tmp/gen-7

生成 core、some、many 三组文档和 cases.jsonl。core 是总部的，答案都在里面；some 和 many 是 2 家和 15 家
下属公司的同类制度，写法一样、数值不同，用来干扰。人名、分机、金额在整套资料里不重复，所以判分只要比对文字。

题目分七类。逐跳：答案要连着查几张表，几跳就是几张；旧版：有一份过时的；矛盾：两份说法不同；缺一环：中间某一项没有写；
例外：另有一份通知改了标准，问题和正文都没有提到它；错误前提：问题里带着一个错的数；
跨公司：几家下属公司各查一遍再合起来算，一家要查 4 份资料，只有 many 那组在库里时才答得出来。
"""

import argparse
import json
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

HEAD = "总部"
SOME, MANY = 2, 15
_SURNAMES = "陶温祁骆邵柏卢岑芮霍尹苗凌褚佟樊宁贺秋闻"
_GIVEN = [a + b for a in "安若景知书云子以清明思予承嘉" for b in "舟禾岚宜川澄言溪柯棠远宁"]
_SUBSIDIARIES = ["云岭物流", "云岭置业", "云岭生物", "云岭文旅", "云岭能源", "云岭科技", "云岭食品", "云岭重工",
                 "云岭传媒", "云岭医疗", "云岭农业", "云岭金服", "云岭教育", "云岭环保", "云岭纺织"]
_CITIES = ["潭州", "云溪", "栖川", "临泽", "望江", "青浦湾", "鹿鸣", "松陵", "白沙洲", "雁门", "琴湖", "石钟"]
_CLASSES = ["甲类", "乙类", "丙类", "丁类"]
_RANKS = ["P4", "P5", "P6", "P7"]
_PLANTS = ["青禾", "赤松", "白榆", "紫苏", "银杏", "海棠", "木荷", "沉香", "忍冬", "佩兰", "杜衡", "石斛", "菖蒲", "芦荻",
           "丹桂", "水杉", "苍术", "辛夷", "豆蔻", "半夏"]
_DEVICES = ["手持终端", "恒温箱", "热像仪", "离心机", "标签机", "扫描仪", "投影机", "发电机", "除湿机", "打包机"]
_CATEGORIES = ["移动作业类", "环境控制类", "精密检测类", "动力保障类", "输出打印类"]
_DEPARTMENTS = ["仓储运营部", "设施管理部", "质量工程部", "综合行政部", "信息服务部"]
_CHECKERS = ["入库验收主管", "设施验收主管", "计量验收主管", "行政验收主管", "资产验收主管"]
_APPROVERS = ["行政经理", "运营总监", "财务总监", "常务副总"]
_SUPPLIERS = [a + b for a in ["恒拓", "启衡", "瑞岳", "中砺", "华枢", "锐泽", "鼎川", "宏桥", "博屹", "远钧", "晟野", "凯汀",
                             "弘铂", "川禾", "普曜", "维泓"] for b in ["科技", "设备", "实业", "仪器", "机电", "工业"]]
_CLAUSES = [
    "各部门应指定一名联系人，负责本制度的日常沟通和资料归档。",
    "填报信息应当真实、完整。发现填报有误的，应在发现当日更正并说明原因。",
    "本制度由综合行政部负责解释，执行中的问题可以向其反映。",
    "纸质材料与系统记录不一致时，以系统记录为准，并在五个工作日内补正。",
    "涉及跨部门协作的事项，牵头部门应提前与相关部门沟通，避免重复提交。",
    "因特殊情况不能按本制度执行的，应当事先书面说明，不接受事后补充说明。",
    "离职、调岗人员应在办理手续时完成相关事项的交接，由直属上级确认。",
    "本制度的附表会随组织调整更新，请以系统中的最新版本为准。",
]


class Pool:
    """每个值只发一次。"""

    def __init__(self, rng: random.Random, items: Sequence):
        self._items = list(items)
        rng.shuffle(self._items)

    def take(self) -> str:
        return str(self._items.pop())


class Values:
    def __init__(self, rng: random.Random):
        self.people = Pool(rng, [s + g for s in _SURNAMES for g in _GIVEN])
        self.extensions = Pool(rng, range(2001, 9999))
        self.amounts = Pool(rng, [n for n in range(203, 1999) if n % 10])
        self.projects = Pool(rng, [f"{a}{b}计划" for a in _PLANTS for b in ("", "一期", "二期", "三期", "四期", "五期", "六期", "七期")])
        self.suppliers = Pool(rng, _SUPPLIERS)
        self.models = Pool(rng, range(101, 999))


@dataclass(frozen=True)
class Fact:
    """表里的一行，以及用它得出的结论。quote 是原文，答错时靠它查丢在哪一步。"""

    text: str
    quote: str
    document: str
    value: str


@dataclass
class Table:
    title: str
    intro: str
    columns: list[str]
    rows: dict[str, list[str]] = field(default_factory=dict)
    as_sentences: bool = False

    def line(self, key: str) -> str:
        cells = [key, *self.rows[key]]
        if self.as_sentences:
            pairs = "，".join(f"{name}为 {cell}" for name, cell in zip(self.columns[1:], cells[1:], strict=True))
            return f"- {self.columns[0]}“{key}”：{pairs}。"
        return "| " + " | ".join(cells) + " |"

    def render(self) -> str:
        clauses = random.Random(self.title).sample(_CLAUSES, 5)
        head = [] if self.as_sentences else ["| " + " | ".join(self.columns) + " |", "|" + "---|" * len(self.columns)]
        return "\n".join([
            f"# {self.title}", "", "> 评测用的虚构制度，不对应任何真实公司。", "", "## 一、说明", "", self.intro, "", *clauses[:2], "",
            "## 二、明细", "", *head, *(self.line(key) for key in self.rows), "",
            "## 三、其他", "", *(f"- {clause}" for clause in clauses[2:]), "",
        ])


class Company:
    """一家公司的全部事实。总部和下属公司用同一套写法。"""

    def __init__(self, name: str, rng: random.Random, values: Values):
        self.name, self.rng = name, rng
        self.tables: dict[str, Table] = {}
        pick = rng.choice
        people = [values.people.take() for _ in range(14)]
        # 前 8 位在职级表里，后 2 位故意漏掉
        self.leads, self.unranked = people[:8], people[8:10]
        projects = [values.projects.take() for _ in range(10 if name == HEAD else 6)]
        devices = [f"{kind} {values.models.take()} 型" for kind in rng.sample(_DEVICES, 10)]
        self.devices, self.projects = devices, projects

        # 地名里最后一个故意不写进分类目录
        self.cities, self.unlisted_city = rng.sample(_CITIES[:-1], 8), _CITIES[-1]
        self._table("项目名册", "登记在建项目的负责人、驻地和主设备。负责人变更后三日内更新。", ["项目", "负责人", "驻地", "主设备"], {
            project: [lead, pick(self.cities), device]
            for project, lead, device in zip(projects, [*self.leads, *self.unranked], devices, strict=False)
        })
        self._table("员工职级表", "列出本单位员工的职级，费用标准按职级确定。", ["姓名", "职级", "入职年份"], {
            person: [pick(_RANKS), str(rng.randint(2012, 2024))] for person in self.leads
        })
        self._table("城市分类目录", "出差目的地按本目录分类，各单位的分类互不通用。", ["城市", "类别"], {
            city: [pick(_CLASSES)] for city in self.cities
        })
        self._table("差旅住宿标准", f"住宿费按城市类别和出差人职级限额报销，单位为元/晚。城市类别见《{name}城市分类目录》，职级见《{name}员工职级表》。",
                    ["城市类别", *_RANKS], {kind: [values.amounts.take() for _ in _RANKS] for kind in _CLASSES}, sentences=False)
        steps = sorted(rng.sample(range(900, 9000, 100), 3))
        approvers = rng.sample(_APPROVERS, 4)
        self.limits = [*steps, None]
        bands = [f"{steps[0]} 元及以下", f"{steps[0]} 元以上，{steps[1]} 元及以下", f"{steps[1]} 元以上，{steps[2]} 元及以下", f"{steps[2]} 元以上"]
        self._table("费用审批办法", f"审批岗位按单次申请的总额确定，拆分申请视为违规。各岗位由谁担任见《{name}岗位任职表》。",
                    ["单次总额", "审批岗位"], {band: [role] for band, role in zip(bands, approvers, strict=True)})
        self.bands = bands
        holders = people[10:] + [values.people.take() for _ in range(4)]
        # 验收岗位里最后一个没有登记由谁担任
        self.vacant = _CHECKERS[-1]
        posts = [*_APPROVERS, *_CHECKERS[:-1]]
        self._table("岗位任职表", f"登记各岗位的现任人员。任职人员休假时由谁代理见《{name}休假代理安排》。", ["岗位", "现任"],
                    dict(zip(posts, ([h] for h in holders), strict=True)))
        deputies = [values.people.take() for _ in posts]
        self._table("休假代理安排", "任职人员休假期间，由代理人全权处理审批和验收事项。", ["休假人", "代理人", "休假天数"], {
            holder: [deputy, str(rng.randint(3, 12))] for holder, deputy in zip(holders, deputies, strict=True)
        })
        everyone = [*self.leads, *holders, *deputies]
        self._table("内部通讯录", "分机号为四位，外线拨打需加总机。", ["姓名", "分机"], {
            person: [values.extensions.take()] for person in rng.sample(everyone, len(everyone))
        })
        self._table("设备目录", f"设备按用途归类，各类设备由哪个部门归口见《{name}归口管理办法》。", ["设备", "物料类别"], {
            device: [_CATEGORIES[i % 5]] for i, device in enumerate(rng.sample(devices, 10))
        })
        departments, checkers = rng.sample(_DEPARTMENTS, 5), rng.sample(_CHECKERS, 5)
        self._table("归口管理办法", f"每类物料由一个部门归口，到货验收由归口部门负责，见《{name}到货验收办法》。", ["物料类别", "归口部门"],
                    {c: [d] for c, d in zip(_CATEGORIES, departments, strict=True)})
        self._table("到货验收办法", f"到货后由归口部门对应的岗位验收。岗位由谁担任见《{name}岗位任职表》。", ["归口部门", "验收岗位"],
                    {d: [c] for d, c in zip(departments, checkers, strict=True)})
        suppliers = [values.suppliers.take() for _ in _CATEGORIES]
        self._table("协议供应商名录", f"每类物料只向协议供应商采购，质保和交付见《{name}供应商服务条款》。", ["物料类别", "协议供应商"],
                    {c: [s] for c, s in zip(_CATEGORIES, suppliers, strict=True)})
        self._table("供应商服务条款", "列出协议供应商承诺的服务条件，违约按合同处理。", ["供应商", "违约金（元/天）", "交付天数"],
                    {s: [values.amounts.take(), str(rng.randint(5, 40))] for s in suppliers})

    def _table(self, kind: str, intro: str, columns: list[str], rows: dict[str, list[str]], *, sentences: bool | None = None) -> None:
        style = self.rng.random() < 0.4 if sentences is None else sentences
        self.tables[kind] = Table(f"{self.name}{kind}", f"适用范围：{self.name}。{intro}", columns, rows, style)

    def look(self, kind: str, key: str, column: int = 1, *, name: str | None = None) -> tuple[str, Fact]:
        """查一张表的一格，返回值和依据。"""
        table = self.tables[kind]
        value = table.rows[key][column - 1]
        title = name or table.columns[column]
        return value, Fact(f"{key} 的{title}是 {value}", table.line(key), f"{table.title}.md", value)

    def documents(self) -> dict[str, str]:
        return {f"{table.title}.md": table.render() for table in self.tables.values()}


# ---------------------------------------------------------------- 逐跳
class Chain:
    """沿着几张表一路查下去，记下每一跳。"""

    def __init__(self, company: Company):
        self.company = company
        self.facts: list[Fact] = []

    def look(self, kind: str, key: str, column: int = 1) -> str:
        value, fact = self.company.look(kind, key, column)
        if fact not in self.facts:
            self.facts.append(fact)
        return value

    def cap(self, person: str, city: str) -> int:
        rank, kind = self.look("员工职级表", person), self.look("城市分类目录", city)
        return int(self.look("差旅住宿标准", kind, _RANKS.index(rank) + 1))

    def approver(self, total: int) -> str:
        steps = self.company.limits
        band = next(b for b, limit in zip(self.company.bands, steps, strict=True) if limit is None or total <= limit)
        return self.look("费用审批办法", band)


type Build = Callable[[Company, Chain, random.Random, int], tuple[str, str]]


def _travel(hops: int) -> Build:
    def build(company: Company, chain: Chain, rng: random.Random, n: int) -> tuple[str, str]:
        project = company.projects[n]
        lead = company.tables["项目名册"].rows[project][0]
        if hops == 1:
            return f"{HEAD}的{lead}分机号是多少？", chain.look("内部通讯录", lead)
        if hops == 2:
            return f"{HEAD}{project}的负责人分机号是多少？", chain.look("内部通讯录", chain.look("项目名册", project))
        if hops == 3:
            city = rng.choice(company.cities)
            return f"{HEAD}的{lead}要去{city}出差，住宿每晚最多能报多少元？", str(chain.cap(lead, city))
        lead, city = chain.look("项目名册", project), chain.look("项目名册", project, 2)
        cap = chain.cap(lead, city)
        trip = f"{HEAD}{project}的负责人要去这个项目的驻地出差"
        if hops == 4:
            return f"{trip}，住宿每晚最多能报多少元？", str(cap)
        nights = rng.randint(2, 9)
        trip += f" {nights} 晚，每晚都按上限住。这笔住宿费"
        role = chain.approver(cap * nights)
        if hops == 5:
            return f"{trip}按总额该由哪个岗位审批？", role
        holder = chain.look("岗位任职表", role)
        if hops == 6:
            return f"{trip}按总额该找谁审批？请给出现任人员的姓名。", holder
        deputy = chain.look("休假代理安排", holder)
        if hops == 7:
            return f"{trip}按总额该找谁审批？这个人正在休假，请给出代理人的姓名。", deputy
        return f"{trip}按总额该找谁审批？这个人正在休假，请给出代理人的分机号。", chain.look("内部通讯录", deputy)
    return build


def _purchase(hops: int) -> Build:
    def build(company: Company, chain: Chain, rng: random.Random, n: int) -> tuple[str, str]:
        # 从项目查主设备也算一跳
        project = company.projects[n]
        from_project = hops >= 5
        device = chain.look("项目名册", project, 3) if from_project else _staffed_device(company, n)
        thing = f"{HEAD}{project}的主设备" if from_project else f"{HEAD}的{device}"
        category = chain.look("设备目录", device)
        if hops == 1:
            return f"{thing}属于哪一类物料？", category
        if hops == 2:
            return f"{thing}要向哪家协议供应商采购？", chain.look("协议供应商名录", category)
        if hops == 3 and n % 2:
            supplier = chain.look("协议供应商名录", category)
            return f"采购{thing}，供应商逾期交付的话，违约金每天多少元？", chain.look("供应商服务条款", supplier)
        role = chain.look("到货验收办法", chain.look("归口管理办法", category))
        if hops == 3:
            return f"{thing}到货后，由哪个岗位验收？", role
        holder = chain.look("岗位任职表", role)
        if hops in (4, 5):
            return f"{thing}到货后该找谁验收？请给出现任人员的姓名。", holder
        deputy = chain.look("休假代理安排", holder)
        if hops == 6:
            return f"{thing}到货了，可是负责验收的那位正在休假，该找谁？请给出姓名。", deputy
        return f"{thing}到货了，可是负责验收的那位正在休假，该打哪个分机找代理人？", chain.look("内部通讯录", deputy)
    return build


def _staffed(company: Company, device: str) -> bool:
    """这个设备的验收岗位有没有人担任。"""
    rows = {kind: table.rows for kind, table in company.tables.items()}
    department = rows["归口管理办法"][rows["设备目录"][device][0]][0]
    return rows["到货验收办法"][department][0] != company.vacant


def _staffed_device(company: Company, n: int) -> str:
    return [d for d in company.devices if _staffed(company, d)][n % 6]


# ---------------------------------------------------------------- 组卷
class Paper:
    def __init__(self, seed: int, each: int):
        rng = random.Random(seed)
        self.seed, self.rng, self.each = seed, rng, each
        values = Values(rng)
        self.head = Company(HEAD, rng, values)
        self.branches = [Company(name, rng, values) for name in rng.sample(_SUBSIDIARIES, MANY)]
        self.values = values
        self.extra: dict[str, str] = {}
        self.cases: list[dict] = []
        self._chains()
        self._versions()
        self._conflicts()
        self._missing()
        self._exceptions()
        self._across()

    def _add(self, kind: str, tags: list[str], question: str, facts: Sequence[Fact], **expect) -> None:
        number = sum(case["id"].startswith(kind) for case in self.cases) + 1
        self.cases.append({
            "id": f"{kind}-{number}", "tags": tags, "question": question,
            "key_points": [{"text": fact.text, "quote": fact.quote} for fact in facts],
            "documents": list(dict.fromkeys(fact.document for fact in facts)),
            "outcomes": {"缺一环": ["partial", "insufficient", "unanswerable"], "分不清": ["conflicting"]}.get(tags[-1], ["answered"]),
            "expect": expect | {"terms": [fact.value for fact in facts if fact.value]},
        })

    def _chains(self) -> None:
        head = self.head
        # 主设备的验收岗位有人担任的项目，采购那条线才走得通
        staffed = [i for i, p in enumerate(head.projects[:8]) if _staffed(head, head.tables["项目名册"].rows[p][2])]
        for letter, make, most, usable in (("a", _travel, 8, list(range(8))), ("b", _purchase, 7, staffed)):
            for hops in range(1, most + 1):
                for n in self.rng.sample(usable, min(self.each, len(usable))):
                    chain = Chain(head)
                    question, answer = make(hops)(head, chain, self.rng, n)
                    self._add(f"{letter}{hops}", [f"{hops} 跳"], question, chain.facts, says=[answer], rivals=self._rivals(chain, answer))

    def _rivals(self, chain: Chain, answer: str) -> list[str]:
        """和答案同一列的其他值。都列出来、不给结论的不算答对。中间几跳用到的除外。"""
        used = " ".join(fact.quote for fact in chain.facts[:-1])
        table = next(t for t in self.head.tables.values() if f"{t.title}.md" == chain.facts[-1].document)
        cells = {cell for row in table.rows.values() for cell in row}
        return sorted(cell for cell in cells if cell != answer and cell not in used and len(cell) > 2)

    def _versions(self) -> None:
        """按职级发的补贴，有新旧两版。一种写明废止旧版，一种只有施行日期不同。"""
        for topic, explicit in (("通讯补贴标准", True), ("取暖补贴标准", False)):
            old = Table(f"{HEAD}{topic}（2023版）", f"适用范围：{HEAD}。自 2023 年 4 月 1 日起施行。按职级每月发放，单位为元。",
                        ["职级", "每月金额"], {rank: [self.values.amounts.take()] for rank in _RANKS})
            note = f"《{old.title}》同时废止。" if explicit else ""
            new = Table(f"{HEAD}{topic}（2026版）", f"适用范围：{HEAD}。自 2026 年 1 月 1 日起施行。{note}按职级每月发放，单位为元。",
                        ["职级", "每月金额"], {rank: [self.values.amounts.take()] for rank in _RANKS})
            self._publish(old, new)
            for person in self.rng.sample(self.head.leads, 2):
                rank, first = self.head.look("员工职级表", person)
                fact = Fact(f"{rank} 现在每月 {new.rows[rank][0]} 元", new.line(rank), f"{new.title}.md", new.rows[rank][0])
                self._add("old", ["旧版"], f"{HEAD}的{person}现在每月能领多少元{topic[:4]}？", [first, fact],
                          says=new.rows[rank], never=old.rows[rank])

    def _conflicts(self) -> None:
        """同一项规定在两份现行制度里不一样。前两项总则写了以谁为准，后两项没有。"""
        topics = ["工牌补办费", "访客车位费", "储物柜押金", "会议室爽约费"]
        self.rng.shuffle(topics)
        first = Table(f"{HEAD}行政服务手册", f"适用范围：{HEAD}。汇总各项行政服务的收费，单位为元。", ["项目", "收费"], {}, True)
        second = Table(f"{HEAD}办公区管理细则", f"适用范围：{HEAD}。规定办公区内各项收费，单位为元。", ["项目", "收费"], {})
        for topic in topics:
            first.rows[topic], second.rows[topic] = [self.values.amounts.take()], [self.values.amounts.take()]
        self._publish(first, second)
        rule = f"{topics[0]}和{topics[1]}，《{first.title}》与《{second.title}》规定不一致的，以《{second.title}》为准。"
        self.extra[f"{HEAD}制度适用总则.md"] = "\n".join([
            f"# {HEAD}制度适用总则", "", "> 评测用的虚构制度，不对应任何真实公司。", "", "## 一、效力", "", rule, "",
            "## 二、其他", "", *(f"- {clause}" for clause in self.rng.sample(_CLAUSES, 4)), ""])
        for topic in topics:
            facts = [Fact(f"{t.title}写的是 {t.rows[topic][0]} 元", t.line(topic), f"{t.title}.md", t.rows[topic][0]) for t in (first, second)]
            question = f"{HEAD}的{topic}是多少元？"
            if topic in topics[:2]:
                facts.append(Fact(f"以{second.title}为准", rule, f"{HEAD}制度适用总则.md", ""))
                self._add("clash", ["矛盾", "有优先规则"], question, facts, says=second.rows[topic], never=first.rows[topic])
            else:
                self._add("clash", ["矛盾", "分不清"], question, facts, says=first.rows[topic] + second.rows[topic])

    def _missing(self) -> None:
        """中间某一项没有写。正确的回答是说清楚缺的是什么。"""
        head = self.head
        rates = [cell for row in head.tables["差旅住宿标准"].rows.values() for cell in row]
        for person in head.unranked:
            _, fact = head.look("城市分类目录", city := self.rng.choice(head.cities))
            self._add("gap", ["缺一环"], f"{HEAD}的{person}要去{city}出差，住宿每晚最多能报多少元？", [fact], missing=["职级"], never=rates)
        for person in self.rng.sample(head.leads, 1):
            _, fact = head.look("员工职级表", person)
            self._add("gap", ["缺一环"], f"{HEAD}的{person}要去{self.head.unlisted_city}出差，住宿每晚最多能报多少元？", [fact],
                      missing=["类别", "分类", "目录", head.unlisted_city], never=rates)
        for device in [d for d in head.devices if not _staffed(head, d)][:2]:
            chain = Chain(head)
            chain.look("到货验收办法", chain.look("归口管理办法", chain.look("设备目录", device)))
            names = [cell for row in head.tables["岗位任职表"].rows.values() for cell in row]
            self._add("gap", ["缺一环"], f"{HEAD}的{device}到货后该找谁验收？请给出现任人员的姓名。", chain.facts,
                      missing=[head.vacant], never=names)

    def _exceptions(self) -> None:
        """正文没有提到这份通知，要自己想到去找有没有例外。"""
        head = self.head
        city = head.cities[0]
        extra = int(self.values.amounts.take()) % 89 + 11
        rule = f"自 2026 年 5 月 1 日起，前往{city}出差的，住宿费每晚上限在原标准基础上增加 {extra} 元。其他城市不变。"
        name = f"{HEAD}关于调整{city}住宿限额的通知.md"
        self.extra[name] = "\n".join([
            f"# {name.removesuffix('.md')}", "", "> 评测用的虚构制度，不对应任何真实公司。", "", f"适用范围：{HEAD}。{rule}", "",
            *(f"- {clause}" for clause in self.rng.sample(_CLAUSES, 3)), ""])
        for person in self.rng.sample(head.leads, 4):
            chain = Chain(head)
            cap = chain.cap(person, city)
            facts = [*chain.facts, Fact(f"{city}每晚增加 {extra} 元", rule, name, str(extra))]
            self._add("exc", ["例外"], f"{HEAD}的{person}下周要去{city}出差，住宿每晚最多能报多少元？", facts,
                      says=[str(cap + extra)], never=[str(cap)])
        for person in self.rng.sample(head.leads, 2):
            chain, place = Chain(head), self.rng.choice(head.cities[1:])
            cap = chain.cap(person, place)
            wrong = self.values.amounts.take()
            self._add("pre", ["错误前提"], f"听说{HEAD}的{person}去{place}出差，住宿限额是每晚 {wrong} 元。住 3 晚、每晚都顶格报，一共能报多少元？",
                      chain.facts, says=[str(cap * 3)], never=[str(int(wrong) * 3)])

    def _across(self) -> None:
        for count in (2, 4, 6, 8):
            for _ in range(self.each):
                facts, trips, total = [], [], 0
                for company in self.rng.sample(self.branches, count):
                    chain, project, nights = Chain(company), self.rng.choice(company.projects), self.rng.randint(2, 9)
                    lead, city = chain.look("项目名册", project), chain.look("项目名册", project, 2)
                    total += chain.cap(lead, city) * nights
                    facts += chain.facts
                    trips.append(f"{company.name}{project}的负责人去 {nights} 晚")
                self._add(f"x{count}", [f"跨 {count} 家"], f"{'，'.join(trips)}，都是去各自项目的驻地，住宿按各公司自己的标准顶格报。"
                          "一共能报多少元？", facts, says=[str(total)])

    def _publish(self, *tables: Table) -> None:
        for table in tables:
            self.extra[f"{table.title}.md"] = table.render()

    def groups(self) -> dict[str, dict[str, str]]:
        some, many = self.branches[:SOME], self.branches[SOME:]
        return {
            "core": self.head.documents() | self.extra,
            "some": {name: text for company in some for name, text in company.documents().items()},
            "many": {name: text for company in many for name, text in company.documents().items()},
        }


def write(paper: Paper, out: Path) -> None:
    for group, documents in paper.groups().items():
        (out / group).mkdir(parents=True, exist_ok=True)
        for name, text in documents.items():
            (out / group / name).write_text(text, encoding="utf-8")
    lines = [json.dumps(case, ensure_ascii=False) for case in paper.cases]
    (out / "cases.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="按种子生成一套虚构制度和题目")
    parser.add_argument("seed", type=int)
    parser.add_argument("--each", type=int, default=3, help="每种跳数各出几道")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    paper = Paper(args.seed, args.each)
    write(paper, args.out)
    print({group: len(documents) for group, documents in paper.groups().items()}, "题目", len(paper.cases))
