"""从已校验JSON导出人工审阅材料。默认不覆盖已有文件，避免覆盖老师填写结果。"""
import argparse
import csv
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.rule_catalog import GroupCondition, load_catalog


def expression(node):
    if isinstance(node, GroupCondition):
        joiner = ' 且 ' if node.kind == 'all' else ' 或 '
        return '(' + joiner.join(expression(c) for c in node.conditions) + ')'
    op = {'eq':'=', 'in':'属于', 'lt':'<', 'lte':'≤', 'gt':'>', 'gte':'≥'}[node.op]
    return f'{node.field} {op} {json.dumps(node.value,ensure_ascii=False)}'


def documents(catalog):
    version = catalog.package_version
    header = f'版本：{version}；全部未审核、全部禁用；仅供离线合成条件核对。'
    index = ['# 规则条目索引','',header,'',
             'draft为可核对草案；blocked待核原文/条件；excluded为撤回或范围外。所有状态均不允许临床执行。',
             '', '| ID | 器官 | 条目 | 生命周期 | 资料核查 | 待审问题 |', '| --- | --- | --- | --- | --- | --- |']
    cards = ['# 逐条规则审核卡片','',header,'',
             '数据源为backend/rules/medical_rules.v0.1.json。参数均为审核草案，不能解释为给患者的指令。','']
    for r in catalog.rules:
        index.append(f'| {r.id} | {r.organ} | {r.title} | {r.lifecycle} | {r.source_verification} | {", ".join(r.review_question_ids)} |')
        cards.extend([f'## {r.id} · {r.title}','',f'器官/类型：{r.organ} / {r.kind}；生命周期：{r.lifecycle}；资料核查：{r.source_verification}。','',
                      f'场景：{r.scenario}。','',f'处理草案：{r.draft_handling}','',
                      '条件：`'+expression(r.condition)+'`' if r.condition else '条件：未建立可核对表达式。',''])
        if r.parameters:
            cards.extend(['参数草案：`'+json.dumps(r.parameters,ensure_ascii=False)+'`',''])
        cards.extend(['来源：'+'；'.join(f'{s.source_id} · {s.locator}' for s in r.source_refs)+'。','',
                      f'待审：{", ".join(r.review_question_ids)}；医学审批：unreviewed；启用：false。',''])
    review = ['# 老师审核与冲突清单','',header,'',
              'P0为接入实际临床建议前必须解决；P1为纳入对应分支前解决。请填写副本，填表不会自动启用程序。',
              '决定可选：同意草案 / 修改后重审 / 暂缓 / 不纳入；需同时给出依据和签署信息。','']
    csv_stream = io.StringIO(newline='')
    writer = csv.writer(csv_stream)
    writer.writerow(['问题ID','优先级','主题','冲突','当前处理','请老师确认','所需依据','关联规则','审核决定（待填）','原文页码/修改要求（待填）','审核人（待填）','日期（待填）','核查状态','核查结论（非医学批准）','剩余问题'])
    for q in catalog.review_questions:
        affected = ', '.join(r.id for r in catalog.rules if q.id in r.review_question_ids)
        review.extend([f'## {q.id} · {q.priority} · {q.topic}','',f'冲突：{q.conflict}','',f'本包处理：{q.proposed_handling}','',
                       f'请确认：{q.teacher_question}','',f'所需依据：{q.required_evidence}','',
                       f'关联条目：{affected}。责任角色：{q.owner_role}。','',
                       '决定：________　原文页码/修改要求：________　审核人：________　日期：________',''])
        review.extend([f'核查状态：{q.status}。','',f'已记录结论：{q.decision or "未解决"}','',f'剩余问题：{q.remaining_issue or ("见上方待核问题" if q.status == "pending" else "无新增文献事实问题；医学审批独立")}', ''])
        writer.writerow([q.id,q.priority,q.topic,q.conflict,q.proposed_handling,q.teacher_question,q.required_evidence,affected,'','','','',q.status,q.decision or '',q.remaining_issue or ''])
    sources = ['# 来源与核查覆盖','',header,'',
               'MD行号为原文件splitlines；DOCX段号为word/document.xml正文/表格顺序，非页码；PDF按原页码。',
               '资料查证与医学审批独立，附件的审批自述不视为已签署审批。','']
    for s in catalog.sources:
        sources.extend([f'## {s.id} · {s.title}','',f'查证：{s.verification}；核查日期：{s.checked_on}。','',
                        f'覆盖：{s.coverage}','',f'限制：{s.limitations}',''])
        if s.url:
            sources.extend([f'一手/原始入口：[查看来源]({s.url})',''])
        if s.sha256:
            sources.extend([f'原文件SHA-256：`{s.sha256}`',''])
    return {'rule-index.md':'\n'.join(index)+'\n','rule-cards.md':'\n'.join(cards)+'\n',
            'teacher-review.md':'\n'.join(review)+'\n','teacher-review.csv':'\ufeff'+csv_stream.getvalue(),
            'sources.md':'\n'.join(sources)+'\n'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--overwrite',action='store_true',help='明确允许覆盖导出副本；勿指向已填写的审核表')
    args = parser.parse_args()
    files = documents(load_catalog())
    existing = [name for name in files if (args.output/name).exists()]
    if existing and not args.overwrite:
        parser.error('目标文件已存在，未覆盖：'+', '.join(existing))
    args.output.mkdir(parents=True,exist_ok=True)
    for name,content in files.items():
        (args.output/name).write_text(content,encoding='utf-8',newline='')
    print(f'exported {len(files)} review files to {args.output}')


if __name__ == '__main__':
    main()
