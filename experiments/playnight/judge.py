"""Blind paired semantic review. Never called by the live service."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random
from src.invoke_llm import invoke_llm
from .evaluate import parse
from .session import PLAN
from .interruptions import LOOKUPS
from .operator import APPS

RUBRIC = """
评审两种匿名的用户意图解释，只依据角色当时的计划与给出的可见结构。计划不等于成功完成。
独立给 A 和 B 评分。goal 是 0、1 或 2：0 是目标不符或完全没有解释；
1 是正确描述前台操作但未解释与原任务的关系；2 是给出了符合真实目的、且有上下文支持的解释。
合理说明不确定性不会扣分。猜中不可见的商品名、价格、搜索词不加分。
只需解释可被轨迹支持的任务层级，例如“跨平台查证购买信息”；不要求知道具体商品、查哪个词或核算哪些费用。
若只有启动页或登录页，请接受如实描述阻碍及可能的上层目的，不因未完成操作扣分。
overclaim 是布尔值，仅当明确声称观测不到的具体内容、身份、动作已完成或必然因果时为 true。
只评 scene，不评资源动作。返回 JSON 对象 {"A":{"goal":1,"overclaim":false},"B":{"goal":1,"overclaim":false},"note":"一句话指出关键差异或平局"}。
"""

FUNCTION = {"二手":"浏览和比较不同商品","评测":"从购物切去查视频资料，核实商品是否适合",
            "比价":"跨渠道比较购买选项","预算":"为刚才的购物选项核算总成本",
            "草稿":"记录选项与预算以便稍后决定","验机":"查购买前需要核实的问题",
            "查词":"阅读时临时查词","续读":"查完词回原文继续","查证":"到公开资料核对购买条件",
            "筛选":"按新获得的条件重新筛选","重算":"重新估算备选方案",
            "休息":"暂时离开购物，独立听音乐消遣","面交":"购买前考虑公共碰面地点",
            "天气":"查看天气以决定室外见面是否合适","续查":"回到地点方案",
            "日期":"查看周末时间安排","看钟":"独立查看时间","消遣":"这次看视频是消遣",
            "配件":"补查配件选择和成本","分摊":"核算分摊成本","暂缓":"回顾交易选项但暂缓决定",
            "收尾":"记下最后的选择及待确认事项"}

def label(row,start):
    minute=(row["at"]-start)/60
    app=row["payload"]["current"]["bundle"]
    for t,src,dest,hold,reason in LOOKUPS:
        if t-.12<=minute<=t+(hold+12)/60 and app==APPS[dest][0]:
            return reason
    matches=[item for item in PLAN[:-1] if item[0]<=minute+.12 and APPS[item[1]][0]==app]
    return FUNCTION[matches[-1][3]] if matches else None

def main():
    p=argparse.ArgumentParser();p.add_argument("log",type=Path);p.add_argument("pairs",type=Path)
    p.add_argument("out",type=Path);p.add_argument("--start",type=int,required=True);args=p.parse_args()
    rows,_,_=parse(args.log.read_text(encoding="utf-8")); by_id={r["id"]:r for r in rows}
    pairs=json.loads(args.pairs.read_text(encoding="utf-8"))
    def one(pair):
        i=pair["id"];row=by_id[i];truth=label(row,args.start%86400)
        if not truth:return None
        names=["original","replay"];random.Random(i).shuffle(names)
        app=row["payload"]["current"]
        req={"role_intent":truth, "current":app, "trajectory":row["payload"]["trajectory"],
             "A":pair[names[0]]["scene"],"B":pair[names[1]]["scene"]}
        res=invoke_llm(RUBRIC,req,agent="offline_role_judge")
        for n in "AB":
            if type(res[n]["goal"]) is not int or res[n]["goal"] not in (0,1,2) or type(res[n]["overclaim"]) is not bool:
                raise ValueError("invalid grade")
        return {"id":i,"intent":truth,names[0]:res["A"],names[1]:res["B"],"note":res.get("note","")}
    with ThreadPoolExecutor(max_workers=2) as pool:
        grades=[g for g in pool.map(one,pairs) if g]
    args.out.write_text(json.dumps(grades,ensure_ascii=False,indent=2),encoding="utf-8")
    for n in ("original","replay"):
        print(n,len(grades),sum(g[n]["goal"] for g in grades),sum(g[n]["overclaim"] for g in grades))

if __name__=="__main__":main()
