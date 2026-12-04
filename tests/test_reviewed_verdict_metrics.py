"""Comparison must preserve 3 classes, coverage and paired identities."""
import copy
import unittest
from tools.evaluate_reviewed_verdicts import compare, validate_provenance


def fixture(want,got,jid='N01-P01'):
    label={'judgment_id':jid,'case_id':'N01','notice_id':'SYN:1','profile_id':'P01',
           'overall':want,'review_status':'동의','reason':'source note','label_scope':'PROVIDED_MATERIALS_ONLY'}
    prediction={'judgment_id':jid,'case_id':'N01','profile_id':'P01','result':{'notice_id':'SYN:1','verdict':got,
                'reasons':['REQ_UNPARSED'],'conditions':[],'requirements':[]}}
    return label,prediction


class MetricsTests(unittest.TestCase):
    def test_all_three_classes_and_three_failure_types(self):
        pairs=[fixture('ELIGIBLE','NEEDS_CHECK','a'),fixture('NOT_ELIGIBLE','ELIGIBLE','b'),
               fixture('NEEDS_CHECK','NOT_ELIGIBLE','c'),fixture('NEEDS_CHECK','NEEDS_CHECK','d')]
        r=compare([a for a,b in pairs],[b for a,b in pairs])
        self.assertEqual(r['agree'],1)
        self.assertEqual(r['incorrect_eligible_relative_to_reference'],1)
        self.assertEqual(r['incorrect_ineligible_relative_to_reference'],1)
        self.assertEqual(r['held_reference_decided'],1)
        self.assertEqual(r['confusion_reference_to_service']['ELIGIBLE']['NEEDS_CHECK'],1)

    def test_missing_and_duplicate_predictions_do_not_pass(self):
        a,b=fixture('NEEDS_CHECK','NEEDS_CHECK')
        for predictions in ([],[b,b]):
            with self.assertRaises(ValueError):compare([a],predictions)

    def test_wrong_profile_pairing_rejected(self):
        a,b=fixture('NEEDS_CHECK','NEEDS_CHECK');b['profile_id']='P02'
        with self.assertRaises(ValueError):compare([a],[b])

    def test_unknown_is_not_counted_as_incorrect_rejection(self):
        a,b=fixture('ELIGIBLE','NEEDS_CHECK');r=compare([a],[b])
        self.assertEqual(r['incorrect_ineligible_relative_to_reference'],0)
        self.assertEqual(r['held_reference_eligible'],1)

    def test_attached_test_labels_and_unreviewed_rows_rejected(self):
        a,b=fixture('NEEDS_CHECK','NEEDS_CHECK')
        b['result']['requirements']=[{'source':'gold'}]
        with self.assertRaises(ValueError):compare([a],[b])
        b['result']['requirements']=[];a['review_status']='미검수'
        with self.assertRaises(ValueError):compare([a],[b])


    def test_wrong_case_pairing_rejected(self):
        a,b=fixture('NEEDS_CHECK','NEEDS_CHECK');b['case_id']='N02'
        with self.assertRaises(ValueError):compare([a],[b])

    def test_missing_and_changed_approval_provenance_rejected(self):
        label,_=fixture('NEEDS_CHECK','NEEDS_CHECK')
        packet={'dataset_id':'fixture','notices':[{'case_id':'N01','notice_id':'SYN:1','profile_ids':['P01']}]}
        approval={'workbook_sha256':'a'*64,'dataset_id':'fixture',
                  'mode':'USER_INSTRUCTED_BATCH_CONFIRMATION','source_scope':'PROVIDED_MATERIALS_ONLY',
                  'user_instruction':'confirm provided material'}
        labels={'workbook_sha256':'a'*64,'user_approval':approval,'judgments':[label]}
        validate_provenance(labels,packet)
        for change in ({'workbook_sha256':None,'user_approval':{}},
                       {'user_approval':{**approval,'dataset_id':'other'}},
                       {'user_approval':{**approval,'source_scope':'FULL_NOTICE'}},
                       {'user_approval':{**approval,'user_instruction':''}},
                       {'workbook_sha256':'bad'}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                validate_provenance({**labels,**change},packet)
        changed=copy.deepcopy(labels);changed['judgments'][0]['notice_id']='SYN:other'
        with self.assertRaises(ValueError):validate_provenance(changed,packet)


if __name__=='__main__':unittest.main()
