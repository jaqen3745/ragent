"""天气，演示数据。"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import Field

from ragent_agent.tools import clock
from ragent_agent.tools.base import ToolContext, ToolError, tool
from ragent_agent.tools.demo import seeded

# 城市 → 纬度，越靠北越冷
_LATITUDES = {
    "北京": 39.9, "上海": 31.2, "广州": 23.1, "深圳": 22.5, "杭州": 30.3, "成都": 30.6, "武汉": 30.6,
    "南京": 32.1, "西安": 34.3, "重庆": 29.6, "长沙": 28.2, "天津": 39.1, "苏州": 31.3, "郑州": 34.7,
    "青岛": 36.1, "大连": 38.9, "厦门": 24.5, "昆明": 25.0, "哈尔滨": 45.8, "三亚": 18.3,
}  # fmt: skip
_WINDS = ("东风", "南风", "西风", "北风", "东南风", "西北风", "东北风", "西南风")


@dataclass(frozen=True)
class _Season:
    base: float
    # 纬度每高一度降多少度
    slope: float
    types: tuple[str, ...]
    humidity: int


_SPRING = _Season(15, 0.5, ("晴", "多云", "阴", "小雨", "阵雨", "多云转晴"), 40)
_SUMMER = _Season(30, 0.3, ("晴", "多云", "雷阵雨", "大雨", "暴雨", "多云转阴"), 60)
_AUTUMN = _Season(18, 0.5, ("晴", "多云", "阴", "小雨", "晴转多云", "多云转晴"), 40)
_WINTER = _Season(5, 0.8, ("晴", "多云", "阴", "小雪", "中雪", "晴转多云", "雾"), 20)
_SEASONS = (_WINTER, _SPRING, _SUMMER, _AUTUMN)


@dataclass(frozen=True)
class _Weather:
    type: str
    current: int
    high: int
    low: int
    humidity: int
    wind: str
    level: str
    air: str

    @property
    def wet(self) -> bool:
        return "雨" in self.type or "雪" in self.type


@tool(
    "weather_query",
    "查询城市天气信息，支持查看当前实时天气和未来多天天气预报，包含温度、湿度、风力、天气状况等信息",
    read_only=True,
)
async def weather_query(
    ctx: ToolContext,
    city: Annotated[str, Field(description="城市名称，如北京、上海、广州等")],
    queryType: Annotated[
        Literal["current", "forecast"], Field(description="查询类型：current(当前天气)、forecast(未来预报)")
    ] = "current",
    days: Annotated[int, Field(description="预报天数，仅forecast模式有效，默认3天，最多7天")] = 3,
) -> str:
    if city not in _LATITUDES:
        raise ToolError("暂不支持查询该城市，当前支持：" + "、".join(_LATITUDES))
    return _forecast(city, min(days, 7) if days > 0 else 3) if queryType == "forecast" else _current(city)


def _current(city: str) -> str:
    today = clock.today()
    w = _generate(city, today)
    lines = [
        f"【{city} 今日天气】", "",
        f"日期: {today:%Y年%m月%d日}", f"天气: {w.type}", f"当前温度: {w.current}°C",
        f"最高温度: {w.high}°C", f"最低温度: {w.low}°C", f"相对湿度: {w.humidity}%",
        f"风向: {w.wind}", f"风力: {w.level}", f"空气质量: {w.air}",
    ]  # fmt: skip
    if w.wet:
        lines += ["", "提示: 今日有降水，出行请携带雨具。"]
    elif w.high >= 35:
        lines += ["", "提示: 今日高温，注意防暑降温。"]
    elif w.low <= 0:
        lines += ["", "提示: 今日气温较低，注意防寒保暖。"]
    return "\n".join(lines)


def _forecast(city: str, days: int) -> str:
    today = clock.today()
    week = [_generate(city, today + timedelta(days=d)) for d in range(days)]
    lines = [f"【{city} 未来{days}天天气预报】", ""]
    for offset, w in enumerate(week):
        day = today + timedelta(days=offset)
        label = ("今天", "明天", "后天")[offset] if offset < 3 else f"{day:%m月%d日}"
        lines += [
            f"📅 {label}（{day:%m-%d}）",
            f"   天气: {w.type} | 温度: {w.low}°C ~ {w.high}°C",
            f"   湿度: {w.humidity}% | {w.wind} {w.level}",
            "",
        ]
    trend = week[-1].high - week[0].high
    if abs(trend) >= 5:
        change, care = ("逐渐升高", "防暑") if trend > 0 else ("逐渐下降", "保暖")
        lines.append(f"趋势: 未来{days}天气温{change}，注意{care}。")
    return "\n".join(lines).strip()


def _generate(city: str, day: date) -> _Weather:
    rng = seeded("weather", city, day)
    latitude, season = _LATITUDES[city], _SEASONS[day.month % 12 // 3]
    base = season.base - (latitude - 25) * season.slope
    high = int(base + 3 + rng.randrange(6))
    low = int(base - 3 - rng.randrange(5))
    current = low + rng.randrange(max(1, high - low))
    kind = rng.choice(season.types)
    humidity = season.humidity + rng.randrange(30)
    if "雨" in kind or "雪" in kind:
        humidity = min(95, humidity + 20)
    wind = rng.choice(_WINDS)
    force = 1 + rng.randrange(5)
    aqi = 30 + rng.randrange(120) + (20 if latitude > 35 else 0)
    air = "优" if aqi <= 50 else "良" if aqi <= 100 else "轻度污染" if aqi <= 150 else "中度污染"
    return _Weather(kind, current, high, low, humidity, wind, f"{force}-{force + 1}级", air)
