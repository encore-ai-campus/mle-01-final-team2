"""Batch confirmation stays hash-bound and never implies full-source verification."""
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import import_three_value_review as imp


class BatchApprovalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.path = self.root / 'input.xlsx'
        self.path.write_bytes(b'synthetic file for hash-bound reader tests')
        self.packet = {'dataset_id': 'test-v2', 'notices': [{'case_id':'N01','notice_id':'SYN:1','source':'TEST','title':'Title','profile_ids':['P01']}],
                       'profiles':[{'profile_id':'P01','summary':'Profile'}]}
        self.approval = {'mode':'USER_INSTRUCTED_BATCH_CONFIRMATION','source_scope':'PROVIDED_MATERIALS_ONLY',
                         'dataset_id':'test-v2','workbook_sha256':hashlib.sha256(self.path.read_bytes()).hexdigest(),
                         'user_instruction':'지적한 항목을 고치고 나머지는 확인 처리'}

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_approval_is_not_implicit_confirmation(self):
        self.assertFalse(imp.validate_batch_approval(self.path,self.packet,None))

    def test_bound_user_instruction_is_accepted(self):
        self.assertTrue(imp.validate_batch_approval(self.path,self.packet,self.approval))

    def test_changed_workbook_rejects_old_confirmation(self):
        self.path.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            imp.validate_batch_approval(self.path,self.packet,self.approval)

    def test_other_dataset_and_full_source_claim_rejected(self):
        for update in ({'dataset_id':'another'}, {'source_scope':'FULL_NOTICE'}, {'user_instruction':''}):
            with self.assertRaises(ValueError):
                imp.validate_batch_approval(self.path,self.packet,{**self.approval,**update})

    def test_provided_material_labels_remain_incomplete_for_whole_notice(self):
        class Sheet:
            def __init__(self, rows, cells=None): self.rows,self.cells=rows,cells or {}
            def iter_rows(self, min_row, min_col, max_col):
                for raw in self.rows:
                    yield [SimpleNamespace(value=raw.get(c),data_type='s') for c in range(min_col,max_col+1)]
            def cell(self,r,c): return SimpleNamespace(value=self.cells.get((r,c)))
        class Book(dict):
            @property
            def sheetnames(self): return list(self)
            def close(self): pass
        book=Book({
            '검수목록':Sheet([{2:'N01',3:'TEST',4:'Title',5:'제공자료확인',6:'조건없음',7:'사용자',8:'2026-12-04'}]),
            '조건입력':Sheet([]),
            '판정입력':Sheet([{2:'N01-P01',3:'N01',4:'P01',5:'Profile',6:'충족',8:'제공자료 근거',9:'출처 문장',10:'동의'}]),
            '프로필':Sheet([],{(8,2):'P01',(8,4):'Profile'})})
        drafts={'judgments':[{'judgment_id':'N01-P01','overall':'NEEDS_CHECK','reason':'old','evidence':'old'}],'conditions':[]}
        (self.root/'review_drafts.json').write_text(json.dumps(drafts),encoding='utf-8')
        with patch.object(imp,'PACKET_DIR',self.root),patch('openpyxl.load_workbook',return_value=book):
            errors,_,_,_=imp.read_review(self.path,self.packet)
            self.assertTrue(errors)
            errors,reviews,_,judgments=imp.read_review(self.path,self.packet,self.approval)
        self.assertEqual(errors,[])
        self.assertFalse(reviews[0]['whole_notice_conditions_complete'])
        self.assertFalse(judgments[0]['whole_notice_conditions_complete'])
        self.assertEqual(judgments[0]['label_scope'],'PROVIDED_MATERIALS_ONLY')


if __name__=='__main__':
    unittest.main()
