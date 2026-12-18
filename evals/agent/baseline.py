"""Pre-change regular-expression router, frozen for comparison."""

import re


def classify(text, has_draft):
    request, _, reference = text.partition("参考正文：")
    request = request.strip(" *#\n")
    editing = re.match(r"^(?:(?:请|帮我|麻烦|能否|可以)\s*)*(?:把.{0,24}(?:改|删)|修改|改写|重写|精修|润色|缩短|删掉|去掉|换个|保留|写得|续写|接着写)", request)
    writing = re.match(r"^(?:(?:请|帮我|麻烦)\s*)*(?:写|撰写|起草|创作|生成|仿写|模仿|参考.{0,60}(?:写|创作))", request)
    writing = writing or re.search(r"(?:并|然后|之后|依据|据此)[，,\s]*(?:(?:请|帮我|麻烦)\s*)*"
                                   r"(?:写|撰写|起草|生成)(?:稿|一篇|文章|帖子)", request)
    research = bool(re.search(r"最新|近期|查证|核实|找资料|搜索|热点|新闻|https?://", request))
    topics = (not re.search(r"原文|全文|阅读链接|https?://", request) and
              bool(re.search(r"推荐.{0,18}选题|寻找.{0,8}热门|选题|热点话题|相关新闻", request)))
    intent = ("revise" if has_draft and editing else "draft" if writing else "topics" if topics else
              "research" if research else "conversation")
    url = re.search(r"https?://[^\s<>）)。，、；！？]+", request) if re.search(r"参考|仿写|模仿|结构", request) else None
    return dict(intent=intent, research=research, inline_reference=bool(reference.strip()),
                reference_url=url.group().rstrip("]") if url else "", query="")
