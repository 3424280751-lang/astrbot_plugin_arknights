"""Generate a fixed, offline ranking table without a saved browser session."""

from html import escape


def rank_html():
    # Keep the column layout independent of the production parser.
    columns = (
        "干员 DPS 总伤 质量 持续 初动 回转 部署费用 模组 DPH 攻击间隔 目标数 "
        "目标选取 用法 计算条件 计算方式 职业 上线时间 DPS排名"
    ).split()
    labels = [
        "新约能天使3使命必达",
        "新约能天使2测试二",
        "新约能天使1测试一",
        "能天使3过载模式",
        "能天使2测试二",
        "能天使1测试一",
    ]
    labels.extend(f"样本干员{i}测试" for i in range(272))
    header = "".join(f"<th>{name}</th>" for name in columns)
    rows = []
    for i, name in enumerate(labels):
        values = [name, 9999 - i, 143323 - 3 * i, *["—"] * 15, i + 1]
        cells = "".join(f"<td> <span>{escape(str(v))}</span> </td>" for v in values)
        rows.append(f"<tr>{cells}</tr>")
    return (
        f"<table><thead><tr>{header}</tr></thead><tbody>{''.join(rows)}</tbody></table>"
    )
