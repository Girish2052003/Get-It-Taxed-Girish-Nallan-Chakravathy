"""Equivalent complete alternatives for endpoints with subset JSON grammars."""
import copy
import itertools
import json
import unittest
import httpx
from getittaxed.config import DEFAULTS
from getittaxed.providers import ProviderError, ProviderGateway, _portable_schema, _validate_shape


class ProviderSchemaTests(unittest.TestCase):
    def schema(self, operator='anyOf'):
        return {'type':'object','properties':{'answer':{'type':'integer'},'read':{'type':'string'},'note':{'type':'string'}},
                operator:[{'required':['answer']},{'required':['read']}],'additionalProperties':False}

    def test_expanded_required_alternatives_preserve_contract_over_all_key_combinations(self):
        # Independent truth table for the original object contract, including
        # both alternatives together, missing branches, bad types and extra keys.
        for operator in ('anyOf','oneOf'):
            schema=self.schema(operator);unchanged=copy.deepcopy(schema);expanded=_portable_schema(schema)
            self.assertEqual(schema,unchanged)
            for keys in itertools.chain.from_iterable(itertools.combinations(('answer','read','note','extra'),n) for n in range(5)):
                for invalid in (False,True):
                    value={key:({'answer':'bad' if invalid else 7,'read':'page','note':'working','extra':1}[key]) for key in keys}
                    matching=int('answer' in keys)+int('read' in keys)
                    valid=('extra' not in keys and not(invalid and 'answer' in keys)
                           and (matching>=1 if operator=='anyOf' else matching==1))
                    for contract in (schema,expanded):
                        if valid: _validate_shape(value,contract)
                        else:
                            with self.assertRaises(ProviderError): _validate_shape(value,contract)
            for alternative in expanded[operator]:
                self.assertEqual(alternative['properties'],schema['properties'])
                self.assertFalse(alternative['additionalProperties'])
                self.assertEqual(alternative['type'],'object')

    def test_endpoint_receives_full_alternatives_but_local_validation_still_rejects_bad_answer(self):
        received=[];answer={'answer':7}
        def handler(request):
            received.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(answer)}}]})
        gateway=ProviderGateway(DEFAULTS,transport=httpx.MockTransport(handler))
        profile={'id':'selected','protocol':'openai_chat','base_url':'http://127.0.0.1:11111/v1',
                 'model':'user-choice','max_output_tokens':200,'capabilities':{'structured_output':True}}
        result=gateway.request_json('planner','Return the requested value.','Synthetic input',self.schema(),profile=profile)
        self.assertEqual(result,{'answer':7})
        sent=received[0]['response_format']['json_schema']['schema']
        self.assertEqual(sent,_portable_schema(self.schema()))
        self.assertTrue(all('properties' in branch for branch in sent['anyOf']))
        answer={'type':'invented','answer':7}
        with self.assertRaises(ProviderError):
            gateway.request_json('planner','Return the requested value.','Synthetic input',self.schema(),profile=profile)

    def test_unrelated_interacting_combinators_are_not_rewritten(self):
        schema={**self.schema(),'not':{'required':['read']}}
        self.assertEqual(_portable_schema(schema),schema)

    def test_repair_retrieval_and_final_answer_are_mutually_exclusive_on_the_wire(self):
        from getittaxed.repair_context import paged_request
        schema={'type':'object','properties':{'answer':{'type':'integer'}},
                'required':['answer'],'additionalProperties':False}
        owner=self
        class Gateway:
            def request_json(self,role,system,prompt,wire,**kwargs):
                _validate_shape({'answer':7},wire)
                read={'read_documents':[{'document':'catalogue','page':1}]}
                _validate_shape(read,wire)
                with owner.assertRaises(ProviderError):
                    _validate_shape({'answer':7,**read},wire)
                with owner.assertRaises(ProviderError):
                    _validate_shape({'read_documents':[{'document':'catalogue','page':'wrong'}]},wire)
                return {'answer':7}
        class Documents:
            required=[]
        result=paged_request(Gateway(),'repair','Synthetic contract',{},schema,Documents(),{},lambda:None,'synthetic')
        self.assertEqual(result,{'answer':7})

    def test_typed_inventory_rejects_prose_branches_and_invalid_predicate_structure(self):
        from getittaxed.planning_schemas import INVENTORY_SCHEMA
        for invalid in (
            {'requirements':[],'scope':{'branches':'Discover every applicable branch'},'issues':[]},
            {'requirements':[{'sheet':'New schedule','target':'D8','metric':'count','description':'Requested count',
                              'refs':[{'sheet':'New schedule','cell':'A2'}],
                              'predicates':[{'op':'gt','value':50}]}],'scope':{},'issues':[]},
            {'requirements':[{'sheet':'New schedule','target':'D8','metric':'count','description':'Requested count',
                              'refs':[{'sheet':'New schedule','cell':'A2'}],
                              'predicates':[{'op':'approximately','value':'50'}]}],'scope':{},'issues':[]},
        ):
            with self.subTest(value=invalid):
                with self.assertRaises(ProviderError): _validate_shape(invalid,INVENTORY_SCHEMA)

    def test_typed_inventory_allows_arbitrary_names_fields_and_thresholds_but_does_not_replace_grounding(self):
        from getittaxed.planning_schemas import INVENTORY_SCHEMA
        from getittaxed.requirements import grounded_refs
        from getittaxed.contracts import PlanError
        citation={'sheet':'Custom schedule Ω','cell':'C9','text':'Count requests with New metric > 73.875'}
        proposal={'requirements':[{'sheet':'Custom schedule Ω','target':'F12','metric':'count',
                    'description':'Apply the current instruction','refs':[citation],
                    'predicates':[{'op':'gt','value':'73.875','field':'New metric'}]}],
                  'scope':{'company':'Future organisation Ñ','branches':['Unfamiliar office'],
                           'period_start':'2031-07-01','period_end':'2031-09-30'},'issues':[]}
        _validate_shape(proposal,INVENTORY_SCHEMA)
        _validate_shape(proposal,_portable_schema(INVENTORY_SCHEMA))
        self.assertEqual(grounded_refs([citation],{('Custom schedule Ω','C9'):[citation['text']]}),[citation])
        with self.assertRaises(PlanError):
            grounded_refs([citation],{('Custom schedule Ω','C9'):['Count requests with New metric > 50']})

    def test_inventory_array_minima_match_existing_grounding_contract(self):
        from getittaxed.planning_schemas import INVENTORY_SCHEMA
        requirement={'sheet':'Custom','target':'D9','metric':'table','description':'Requested detail',
                     'refs':[{'sheet':'Custom','cell':'A1'}],
                     'output_columns':[{'heading':'New field','role':'value','refs':[{'sheet':'Custom','cell':'A2'}]}]}
        valid={'requirements':[requirement],'scope':{},'issues':[]}
        for location in ('companies','refs','columns','column_refs'):
            invalid=copy.deepcopy(valid)
            if location=='companies': invalid['scope']['companies']=[]
            elif location=='refs': invalid['requirements'][0]['refs']=[]
            elif location=='columns': invalid['requirements'][0]['output_columns']=[]
            else: invalid['requirements'][0]['output_columns'][0]['refs']=[]
            with self.subTest(location=location):
                with self.assertRaises(ProviderError): _validate_shape(invalid,INVENTORY_SCHEMA)
                with self.assertRaises(ProviderError): _validate_shape(invalid,_portable_schema(INVENTORY_SCHEMA))
        _validate_shape(valid,INVENTORY_SCHEMA)
        # Existing scope normalization permits empty unused references when no
        # company, branch or period is declared on this workbook page.
        _validate_shape({'requirements':[],'scope':{'metadata':{'requirement_refs':[],'period_refs':[]}},'issues':[]},INVENTORY_SCHEMA)
        _validate_shape([{'value':1}],{'type':'array','minItems':1,'items':{'type':'object'}})
        with self.assertRaises(ProviderError): _validate_shape([],{'type':'array','minItems':1})


if __name__=='__main__': unittest.main()
