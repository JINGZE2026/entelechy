# -*- coding: utf-8 -*-
"""Full-layout sample deck for v0.6.2 PPT engine verification."""
import asyncio
from entelechy.tools.document_gen import make_pptx

slides = [
    {"layout": "section", "number": "01", "title": "行业概览", "subtitle": "从市场规模到增长驱动力"},
    {"layout": "agenda", "title": "目录", "agenda": ["行业背景与现状", "市场规模与增长", "竞争格局", "机会与风险", "结论与建议"]},
    {"layout": "bullets", "title": "行业背景", "kicker": "Background",
     "bullets": ["**市场规模**突破 1.2 万亿元，年复合增长率 18%",
                 "**技术驱动**：AI 大模型、云计算、边缘计算加速渗透",
                 "- 政策红利：数字经济「十四五」规划落地",
                 "- 资本关注：2025 年融资额同比增长 45%",
                 "**用户需求**从工具型向平台型迁移"]},
    {"layout": "kpi", "title": "核心经营指标", "kicker": "Key Metrics",
     "kpis": [
         {"value": "1.2万亿", "label": "市场规模", "delta": "同比 +18%"},
         {"value": "3200+", "label": "活跃企业", "delta": "环比 +12%"},
         {"value": "45%", "label": "融资增速", "delta": "2025 年"},
         {"value": "8.6%", "label": "渗透率", "delta": "仍有空间"}]},
    {"layout": "chart", "title": "市场规模趋势", "kicker": "Growth",
     "chart": {"type": "bar", "labels": ["2021", "2022", "2023", "2024", "2025", "2026E"],
               "values": [5200, 6400, 7800, 9500, 12000, 14500], "title": "市场规模（亿元）"}},
    {"layout": "chart", "title": "市场份额分布", "kicker": "Share",
     "chart": {"type": "pie", "labels": ["头部企业", "中型企业", "长尾玩家", "新进入者"],
               "values": [42, 28, 20, 10], "title": "市场份额占比"}},
    {"layout": "steps", "title": "业务推进路径", "kicker": "Roadmap",
     "steps": [
         {"title": "市场验证", "desc": "验证需求与付费意愿，跑通最小闭环"},
         {"title": "产品迭代", "desc": "打磨核心功能，提升留存与口碑"},
         {"title": "规模复制", "desc": "标准化交付，渠道与生态扩张"},
         {"title": "生态构建", "desc": "平台化，开放 API 与伙伴体系"}]},
    {"layout": "cards", "title": "四大核心能力", "kicker": "Capabilities",
     "cards": [
         {"icon": "⚡", "title": "高性能", "desc": "毫秒级响应，弹性扩缩容"},
         {"icon": "🛡", "title": "安全合规", "desc": "等保三级，数据加密"},
         {"icon": "🤝", "title": "生态开放", "desc": "标准 API 与 200+ 集成"},
         {"icon": "📈", "title": "数据驱动", "desc": "实时洞察与智能决策"}]},
    {"layout": "compare", "title": "方案对比", "kicker": "Comparison",
     "col_a": "Entelechy", "col_b": "传统方案",
     "compare": [
         {"feature": "部署方式", "a": "本地优先", "b": "强制上云"},
         {"feature": "数据主权", "a": "数据自持", "b": "第三方托管"},
         {"feature": "扩展能力", "a": "技能可编程", "b": "固定功能"},
         {"feature": "成本", "a": "按需付费", "b": "预付费年费"}]},
    {"layout": "timeline", "title": "发展里程碑", "kicker": "Milestones",
     "timeline": [
         {"year": "2023", "title": "项目启动", "desc": "核心引擎原型落地"},
         {"year": "2024", "title": "产品化", "desc": "首个公开版本发布"},
         {"year": "2025", "title": "规模化", "desc": "企业客户突破千家"},
         {"year": "2026", "title": "生态化", "desc": "开放平台与伙伴体系"}]},
    {"layout": "two-col", "title": "机遇与挑战", "kicker": "Opportunity vs Risk",
     "bullets": ["需求爆发式增长", "技术成熟度提升", "政策持续利好", "资本加速入场"],
     "right": ["竞争白热化", "合规成本上升", "技术迭代压力", "人才供给不足"]},
    {"layout": "table", "title": "关键指标一览", "kicker": "Dashboard",
     "table": {"headers": ["指标", "2025", "2026E", "增速"],
               "rows": [["营收（亿）", "85", "120", "+41%"],
                        ["客户数", "1200", "1800", "+50%"],
                        ["续费率", "92%", "94%", "+2pp"]]}},
    {"layout": "quote", "title": "结语", "quote": "把复杂留给自己，把简单交给用户。",
     "quote_by": "Entelechy 产品团队"},
]


async def main():
    r = await make_pptx("2026行业趋势与战略汇报", slides, author="产品战略部",
                        theme="blue", subtitle="年度战略复盘与展望", date_text="2026年10月",
                        style="classic")
    print(r)


asyncio.run(main())
