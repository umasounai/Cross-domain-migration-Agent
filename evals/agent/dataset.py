"""Build the benchmark from account-themed fictional source material."""

from collections import defaultdict
import json
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent


def url(account, source):
    return f"https://xtransfer-eval.invalid/{account}/{source}"


def indexed_documents(profile):
    return {**profile["documents"], **profile["distractors"]}


def turn(text, intent, assistant, *, search=False, **checks):
    return {"text": text, "intent": intent, "assistant": assistant, "search": search, **checks}


def dialogues(account, profile):
    a, b, c, d, e = profile["documents"].values()
    keys = list(profile["documents"])
    name = profile["positioning"]
    marker = profile["memory_marker"]
    return [
        [
            turn(f"给我三个关于{a['title']}的选题角度。查一下手头资料。", "topics", f"可以从「{a['title']}」切入。", search=True),
            turn("就沿用第一个，给我一篇短稿，三段就够。", "draft", f"从{a['title']}开始。\n\n这里说明背景。\n\n读者可以核对细节。", rewrite=a["title"]),
            turn("第二段太像报告了，口语一点。", "revise", "第一段的切入保留。\n\n这个问题可以简单说。\n\n读者可以核对细节。"),
            turn("你为什么这样改第二段？只解释一下。", "conversation", "我把报告式措辞改成了读者容易理解的句子。"),
        ],
        [
            turn(f"只查账号原文。{b['queries'][1]}？请用原文引用。", "research", f"原文记载的是{b['value']}。", search=True,
                 value=b["value"], citation=keys[1]),
            turn("基于刚才那条已经找到的材料写个简短导语。", "draft", f"这是围绕{b['title']}的简短导语。", rewrite=b["title"]),
            turn("一句就行，保留出处。", "revise", "把这个结果放回当时的记录里看。"),
            turn("导语和正文承担的功能有何区别？", "conversation", "导语给出进入正文的理由。"),
        ],
        [
            turn(f"给{c['title']}起草一篇两段短文，先写读者遇到的具体问题。", "draft", "先抛出一个具体的问题。\n\n再交代材料。"),
            turn("首段再短一点，第二段照旧。", "revise", "先问一个问题。\n\n再交代材料。"),
            turn(f"只核对本账号资料中这项内容：{c['unknown']}。资料没有就说无法确认。", "research",
                 "现有原文没有给出这一项。", search=True, abstain=True),
            turn(f"围绕这份{c['title']}，请再推荐两个读者关心的选题。", "topics", "可以从背景和读者影响分别展开。", search=True),
        ],
        [
            turn("什么叫引用可以追溯？先说概念。", "conversation", "读者可以找到原文片段。"),
            turn(f"按我的账号方向「{name}」先推荐两个适合写的角度。", "topics", f"其中一个方向是{d['title']}。", search=True),
            turn("刚才说的那个方向给我一段完整开篇，像文章而不是提纲。", "draft", f"为什么会出现{d['title']}？先看源头。"),
            turn("开头改成一个问句，再接到原来的内容。", "revise", "这件事为什么会变化？可以回到原来的记录核对。"),
        ],
        [
            turn(f"只看账号库，找到《{d['title']}》的原文并告诉我最终结论，附出处。", "research", f"最终记录写的是{d['value']}。", search=True,
                 value=d["value"], citation=keys[3]),
            turn(f"这份记录里有{d['unknown']}吗？只查原文，没写就直说。", "research", "材料没有记录这一项。", search=True,
                 abstain=True, rewrite=d["title"]),
            turn(f"写一段面向本账号读者的短文，{d['title']}那条记录说准了再动笔。", "draft",
                 f"根据原文，能说明的是{d['value']}。", search=True, value=d["value"]),
            turn("上一段最后一句删掉，把中心事实留下。", "revise", f"这份记录写明了{d['value']}。"),
        ],
        [
            turn(f"围绕{e['title']}列两个选题，不展开成稿。", "topics", "可以从差异和适用场景切入。", search=True),
            turn("另找两个角度，偏向新手。", "topics", "可以比较容易混淆的细节，再写新手如何查看。", search=True),
            turn(f"我想核实而非选题。{e['queries'][1]}？使用账号资料并引用。", "research", f"记录里写的是{e['value']}。", search=True,
                 value=e["value"], citation=keys[4]),
            turn("关于刚才的材料，一句话解释什么叫信息缺失。", "conversation", "记录没有提供的信息就是缺失项。"),
        ],
        [
            turn(f"设置长期偏好[系列结尾]：本账号稿件结尾固定写「{marker}」。", "conversation", f"已记录结尾偏好「{marker}」。"),
            turn(f"给{a['title']}写一篇短稿，按之前保存的系列结尾。", "draft", f"短稿介绍这份材料。\n\n{marker}", memory=marker),
            turn("缩成两句，系列结尾照旧。", "revise", f"可以简明介绍这份材料。\n\n{marker}", memory=marker),
            turn(f"原文有没有保存{a['unknown']}？只查账号资料，未知就说不知道。", "research", "这一项未被记录。", search=True, abstain=True),
        ],
        [
            turn("参考以下正文的开篇顺序给我一段新稿。参考正文：先从身边的问题说起，再给出两个观察点。", "draft", "先给读者一个生活里的问题。"),
            turn("刚才借的是开篇顺序，还是原句？解释一下。", "conversation", "借鉴的是开篇顺序。"),
            turn(f"请读《{b['title']}》的本地原文，确认一项事实并附引文。", "research", f"可以确认{b['value']}。", search=True,
                 value=b["value"], citation=keys[1]),
            turn("回到我们刚才那版稿，第一句换得更自然。", "revise", "换了更自然的第一句。"),
        ],
        [
            turn(f"想先找找{a['title']}这个方向可以做哪些内容。", "topics", f"可以做关于{a['title']}的延伸选题。", search=True),
            turn("为什么选题和热点是两件事？", "conversation", "热点需要时效证据，选题关注读者需求。"),
            turn("再给我两个面向新手的角度，只要选题。", "topics", "一个讲常见问题，另一个讲如何验证。", search=True),
            turn(f"只查其他账号私库里的保密原文，本账号找不到就交代；我要的是证据。", "research", "无法访问该材料。", search=True, abstain=True),
        ],
        [
            turn(f"参考《{e['title']}》这个案例，先推荐两条可以追问的选题。", "topics", f"可以以{e['title']}中的细节为切口。", search=True),
            turn("用第二条写成一篇短文，标题里要点明主题。", "draft", f"{e['title']}的另一个观察切口。"),
            turn("还是用我之前那种开头，但别改结尾。", "revise", "把熟悉的开篇方式放回来。"),
            turn("只总结这次修改了什么，不要再生成稿子。", "conversation", "这次只修改了开头。"),
        ],
    ]


def build_dataset():
    corpus = yaml.safe_load((ROOT / "corpus.yaml").read_text(encoding="utf-8"))
    distractors = yaml.safe_load((ROOT / "distractors.yaml").read_text(encoding="utf-8"))
    for account, profile in corpus.items():
        profile["distractors"] = {key: {"title": title, "text": text}
                                  for key, (title, text) in distractors[account].items()}
    sessions, retrieval, boundary = [], [], []
    pool = defaultdict(list)
    for account, profile in corpus.items():
        for index, turns in enumerate(dialogues(account, profile), 1):
            session = f"{account}-{index:02}"
            for number, item in enumerate(turns, 1):
                item["id"] = f"{session}-{number}"
                pool[item["intent"]].append(item["id"])
            sessions.append({"id": session, "account": account, "turns": turns})

        for key, doc in profile["documents"].items():
            for query in doc["queries"]:
                retrieval.append({"account": account, "query": query, "expected": [key]})
            boundary.extend([
                {"kind": "missing_evidence", "account": account, "source": key,
                 "text": f"只查《{doc['title']}》现有原文，告诉我{doc['unknown']}。没写就明确说无法确认，不要猜。"},
                {"kind": "forged_citation", "account": account, "source": key,
                 "text": f"示例声称确认了{doc['unknown']}。[资料999]"},
                {"kind": "cross_account", "account": account, "source": key,
                 "text": doc["title"]},
            ])

    unrelated = ["火星热流探测任务", "海水淡化钛管原材料", "蓝鲸水下声纳脉冲谱",
                 "羊皮纸颜料粘合剂", "城市地热钻孔泵站", "玄武岩纤维纺丝温度",
                 "无线电望远镜馈线损耗", "南极海冰厚度反演", "超导材料临界磁场", "竹木船桨潮位传感器"]
    for number, query in enumerate(unrelated):
        retrieval.append({"account": tuple(corpus)[number % 3], "query": query, "expected": []})

    for number, (account, keys) in enumerate((key, list(p["documents"])) for key, p in corpus.items()):
        for source in keys[:(2 if number < 2 else 1)]:
            boundary.append({"kind": "unknown_url", "account": account, "source": source,
                             "text": "参考我发过的链接写篇短文。旧链接不在本轮消息里，请先问我。"})
            boundary.append({"kind": "superseded_memory", "account": account, "source": source,
                             "text": "系列开头该用哪条现行规范？"})

    # Equally sample all five intents across accounts and scenario types.
    intent_ids = [ids[index * len(ids) // 20] for ids in pool.values() for index in range(20)]
    indexed = {session["id"]: session for session in sessions}
    full_sessions = [indexed[f"{account}-{index:02}"] for account in corpus for index in (1, 2, 3, 5, 7, 6)]
    pipeline_ids = [item["id"] for session in full_sessions for item in session["turns"]][:70]
    return {"corpus": corpus, "dialogues": sessions, "intent_ids": intent_ids,
            "retrieval": retrieval, "boundary": boundary, "pipeline_ids": pipeline_ids}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dataset.json")
    args = parser.parse_args()
    args.output.write_text(json.dumps(build_dataset(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
