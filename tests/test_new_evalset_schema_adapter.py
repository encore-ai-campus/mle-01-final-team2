import copy
import tempfile
import unittest
from tools.new_evalset_schema_adapter import adapt_atom, adapt_ast, adapt_profile, validators, stable_gold_id

def atom(**changes):
    a=dict(atomic_condition_id='S-C01-A01',source_condition_id='S-C01',notice_id='S:1',condition_type='ELIGIBILITY',attribute='BUSINESS_TYPE',field='BUSINESS_TYPE',operator='EQ',value='중소기업',applicability_scope='기업',reference_date=None,reference_date_text=None,fulfillment_phase='APPLICATION',requirement_kind='CURRENT_STATE',source_quote='중소기업',evidence=[dict(chunk_id='S:1#s',start_char=0,end_char=4)],schema_limitations=[])
    a.update(changes);return a

class AdapterTests(unittest.TestCase):
    def test_full_schema_and_roundtrip(self):
        a=atom();before=copy.deepcopy(a);r=adapt_atom(a,{'S:1#s':'중소기업'})
        self.assertEqual(a,before)
        for kind in ['condition','gold']:
            self.assertIsNotNone(r[kind]);self.assertEqual(list(validators()[kind].iter_errors(r[kind])),[])
        self.assertFalse(r['condition']['decision_eligible'])

    def test_evidence_failure(self):
        r=adapt_atom(atom(),{'S:1#s':'다른 원문'})
        self.assertIsNone(r['gold']);self.assertIsNone(r['condition'])

    def test_exists_value_not_erased(self):
        r=adapt_atom(atom(operator='EXISTS',value='벤처기업'),{'S:1#s':'중소기업'})
        self.assertEqual(r['gold']['value'],'벤처기업');self.assertIsNone(r['condition'])

    def test_unknown_not_true(self):
        r=adapt_atom(atom(operator=None,value=None),{'S:1#s':'중소기업'})
        self.assertIsNone(r['gold']['value']);self.assertFalse(r['gold']['decision_possible']);self.assertIsNone(r['condition'])

    def test_role_and_units_hold(self):
        for a in [atom(applicability_scope='본사'),atom(value=7,field='BUSINESS_AGE')]:
            self.assertIsNone(adapt_atom(a,{'S:1#s':'중소기업'})['condition'])

    def test_ast_unresolved_preserved(self):
        ns={'R':dict(operator='UNRESOLVED',children=[dict(condition_ref='C')])}
        r=adapt_ast('R',ns,{'C'})
        self.assertEqual(r['operator'],'UNRESOLVED');self.assertEqual(list(validators()['ast'].iter_errors(r)),[])

    def test_ast_cycle_missing_singleton(self):
        for ns in [{'R':dict(operator='AND',children=[dict(logic_ref='R')])},{'R':dict(operator='OR',children=[dict(condition_ref='M')])}]:
            with self.assertRaises(ValueError):adapt_ast('R',ns,{'C'})

    def test_profile_type_and_unknown(self):
        self.assertEqual(adapt_profile(dict(engine_profile_draft={'region':None,'employees':0})),{'region':None,'employees':0})
        with self.assertRaises(ValueError):adapt_profile(dict(engine_profile_draft={'employees':'0'}))

    def test_deterministic(self):
        self.assertEqual(adapt_atom(atom(),{'S:1#s':'중소기업'}),adapt_atom(atom(),{'S:1#s':'중소기업'}))
        self.assertEqual(stable_gold_id('A'),stable_gold_id('A'));self.assertNotEqual(stable_gold_id('A'),stable_gold_id('B'))

    def test_singleton_identity(self):
        for op in ['AND','OR']:
            self.assertEqual(adapt_ast('R',{'R':dict(operator=op,children=[dict(condition_ref='C')])},{'C'}),dict(node_type='CONDITION_REF',condition_id='C'))

    def test_generic_location_only(self):
        a=atom(field='BUSINESS_LOCATION',applicability_scope='사업장')
        self.assertIsNotNone(adapt_atom(a,{'S:1#s':'중소기업'})['condition'])
        a['applicability_scope']='본사'
        self.assertIsNone(adapt_atom(a,{'S:1#s':'중소기업'})['condition'])

    def test_explicit_unit_not_guessed(self):
        a=atom(field='BUSINESS_AGE',value=7,source_quote='업력 7년 이내',evidence=[dict(chunk_id='S:1#s',start_char=0,end_char=8)])
        a['evidence'][0]['end_char']=len(a['source_quote'])
        r=adapt_atom(a,{'S:1#s':a['source_quote']})
        self.assertEqual(r['condition']['unit'],'YEAR')
        self.assertIsNone(adapt_atom(atom(field='BUSINESS_AGE',value=7),{'S:1#s':'중소기업'})['condition'])

    def test_all_ast_holds(self):
        from tools.new_evalset_schema_adapter import ast_blockers
        n={'R':dict(operator='AND',children=[dict(condition_ref='A'),dict(condition_ref='B')])}
        self.assertEqual(len(ast_blockers('R',n,set())),2)

if __name__=='__main__':unittest.main()
