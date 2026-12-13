"""Chapter guide transcriptions. Missing cells are unreported, never a zero quote."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Amount = Annotated[int, Field(strict=True, ge=0)]
Material = Literal["木材", "铁矿", "石料"]
Resource = Literal["木材", "铁矿", "石料", "粮食", "铜币"]
Bonus = Literal["天赋经验", "城外领地上限", "兵力", "生铁", "良品打造材料箱", "相马令"]


def _format_amounts(values: dict[str, int]) -> str:
    return "、".join(f"{key}{'+' if key == '城外领地上限' else ''}{value}" for key, value in values.items())


class ChapterTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    cost: dict[Material, Amount]
    printed_cost: dict[Material, Amount] | None = None
    reward: dict[Resource, Amount]
    bonus: dict[Bonus, Amount] = Field(default_factory=dict)
    note: str = ""

    def describe(self) -> str:
        parts = [self.name]
        if self.cost:
            parts.append("消耗" + _format_amounts(self.cost))
        if self.reward or self.bonus:
            parts.append("奖励" + _format_amounts({**self.reward, **self.bonus}))
        if self.note:
            parts.append(self.note)
        return "，".join(parts)


class ChapterProfile(BaseModel):
    """One chapter, with task-column subtotals distinct from the chapter payout."""

    model_config = ConfigDict(extra="forbid")

    season: str = Field(pattern=r"^S[1-9][0-9]*$")
    chapter: int = Field(strict=True, gt=0)
    title: str = ""
    chapter_reward: dict[Literal["黄金", "铜币", "鸡腿"], Amount]
    inner_land_level: int | None = Field(default=None, strict=True, gt=0)
    inner_land_count: int | None = Field(default=None, strict=True, gt=0)
    tasks: list[ChapterTask] = Field(min_length=1)
    total_cost: dict[Material, Amount]
    printed_total_cost: dict[Material, Amount] | None = None
    total_reward: dict[Resource, Amount]
    guide_note: str = ""

    @model_validator(mode="after")
    def check_columns(self) -> ChapterProfile:
        if (self.inner_land_level is None) != (self.inner_land_count is None):
            raise ValueError("inner land level and count must be specified together")
        columns = [
            ("cost", self.total_cost, [t.cost for t in self.tasks]),
            ("reward", self.total_reward, [t.reward for t in self.tasks]),
        ]
        corrected = [t for t in self.tasks if t.printed_cost is not None]
        if bool(corrected) != (self.printed_total_cost is not None) or any(not t.note for t in corrected):
            raise ValueError("cost corrections require the original subtotal and a note on each corrected row")
        if self.printed_total_cost is not None:
            columns.append(("printed_cost", self.printed_total_cost,
                            [t.cost if t.printed_cost is None else t.printed_cost for t in self.tasks]))
        for column, total, rows in columns:
            for key in total.keys() | set().union(*rows):
                if sum(row.get(key, 0) for row in rows) != total.get(key):
                    raise ValueError(f"chapter {self.chapter}: {column} subtotal mismatch for {key}")
        return self

    def searchable_terms(self) -> list[str]:
        # Chapter numbers disambiguate recurring objectives such as 君王殿 and 军营.
        return [f"第{self.chapter}章{task.name}" for task in self.tasks]

    def summary_lines(self) -> list[str]:
        payout = _format_amounts(self.chapter_reward)
        if self.inner_land_count is not None:
            payout += f"、内城{self.inner_land_level}级地+{self.inner_land_count}块"
        lines = [f"整章奖励为{payout}。"]
        if self.guide_note:
            lines.append(f"作者注记「{self.guide_note}」。")
        lines.append(f"任务合计消耗{_format_amounts(self.total_cost) or '未列'}，"
                     f"奖励{_format_amounts(self.total_reward)}。")
        lines.extend(f"{i}. {task.describe()}" for i, task in enumerate(self.tasks, 1))
        return lines
