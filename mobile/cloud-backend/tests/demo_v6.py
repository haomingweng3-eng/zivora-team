"""Synthetic competition demo for the V6 harness. The judge checks both downloaded outputs."""
import json
import re
import time
from benchmark_v5_unseen import book,check
from benchmark_v6 import Candidate,body


class Reconciliation(Candidate):
    def check_case(self):
        variant = self.n==38
        orders = [["单号","姓名","发货数","状态"],["A","小青",13 if variant else 10,"正常"],
                  ["B","小青",6,"正常"],["C","小红",4,"取消"]]
        receipts = [["A","小青",3],["A","小青",5],["B","小青",6],["","小青",2]]
        if variant:
            orders = [["订单编码","收件人","件数","进度"],*orders[:0:-1]]
            raw = json.dumps([dict(zip(["订单编码","收件人","已收"],r)) for r in reversed(receipts)],ensure_ascii=False).encode()
        else:
            raw = ("单号,姓名,签收数\n"+"\n".join(",".join(map(str,row)) for row in receipts)).encode()
        original = book({"发货":orders})
        ids = [self.upload("sent.xlsx",original),self.upload("signed.json" if variant else "signed.csv",raw)]
        rid = self.submit("这批发货和签收好像对不上。把差异查出来，做一份我能继续修改的明细，再给我一份简短说明。原文件别动。",*ids)
        for _ in range(500):
            if self.db.get_run(rid)["steps"]:
                break
            time.sleep(.04)
        check(self.submit("取消单单列，不计入差额。请列出有效发货总件数、已匹配签收总件数、账面差额和未匹配件数，明细标出原始行号。")==rid,"未接收插话")
        msg = self.wait(rid)
        for aid,data in zip(ids,[original,raw]):
            check(self.client.get("/api/uploads/"+aid).content==data,"硬伤·原件变化")
        rows = self.rows(msg)
        doc = body(self,msg,"docx")
        numbers = lambda s: set(re.findall(r"(?<!\d)\d+(?!\d)",str(s)))
        totals = {"19" if variant else "16","14","5" if variant else "2","2"}
        for name,text in (("明细",str(rows)),("说明",doc)):
            check(totals<=numbers(text),name+"缺少合计或差额")
            check(re.search("未匹配|未关联|单号.{0,5}(?:空|缺失)|缺.{0,2}单号|无单号|待确认|待核",text),name+"未说明无单号项")
            check(re.search("取消|作废",text),name+"遗漏取消项")
        check(any("A" in str(r) and {"13" if variant else "10","8","5" if variant else "2"}<=numbers(r) for r in rows),"分批订单错误")
        check(any("B" in str(r) and "6" in numbers(r) for r in rows),"第二订单缺失")
        check(any("C" in str(r) and "4" in numbers(r) for r in rows),"取消项未单列")
        check(re.search("行|索引|记录号",str(rows)),"无原始行号")
        check(len(msg["meta"]["attachments"])==2,"附件数量有误")
