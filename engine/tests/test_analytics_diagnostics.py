"""Reproducible, bounded analytics advice without disclosing unrelated settings."""
import copy
import json
import unittest

from getittaxed.analytics import _diagnostics
from getittaxed.contracts import fingerprint
from getittaxed.intelligence.registry import AlgorithmRegistry


class DiagnosticAttribution(unittest.TestCase):
    def setUp(self):
        self.rows=[{"date":f"2026-03-{d:02d}", "value":str(n)} for d,n in enumerate([8,3,7,9,0,1,13],1)]

    def test_consumed_defaults_overrides_and_adapter_identity_bind_actual_scores(self):
        config={"api_key":"never-in-receipt","local_assets":{"ewma":"/private/path"},
                "algorithm_parameters":{"ewma":{"alpha":0.75},"isolation_forest":{"n_trees":8,"seed":42}}}
        before=copy.deepcopy(config)
        result=_diagnostics(self.rows,config)
        self.assertEqual(config,before)
        self.assertEqual(result,_diagnostics(self.rows,config))
        self.assertNotIn("never-in-receipt",json.dumps(result))
        self.assertNotIn("/private/path",json.dumps(result))
        models={m["id"]:m for m in result["models"]}
        self.assertEqual({"ewma","cusum","isolation_forest"},set(models))
        self.assertEqual({"alpha":0.75,"max_items":2048},models["ewma"]["parameters"])
        self.assertEqual(0.5,models["cusum"]["parameters"]["allowance"])
        self.assertEqual(2,models["cusum"]["parameters"]["warmup"])
        self.assertEqual(42,models["isolation_forest"]["parameters"]["seed"])
        self.assertEqual(8,models["isolation_forest"]["parameters"]["n_trees"])
        for identity,record in models.items():
            adapter=AlgorithmRegistry().get(identity)
            self.assertEqual(adapter.spec.implementation_version,record["implementation_version"])
            self.assertEqual(adapter.spec.backend,record["backend"])
            self.assertEqual("ok",record["status"])
            self.assertEqual(7,record["score_count"])
            values=[r["value"] for r in self.rows]
            payload={"values":values} if identity!="isolation_forest" else {"matrix":[[v] for v in values]}
            scores=adapter.run(payload,config=record["parameters"])["scores"]
            self.assertEqual(fingerprint(scores),record["scores_sha256"])
            self.assertEqual(fingerprint({k:v for k,v in record.items() if k!="receipt_sha256"}),record["receipt_sha256"])
        mutated=copy.deepcopy(config)
        mutated["algorithm_parameters"]["ewma"]["alpha"]=0.25
        updated=_diagnostics(self.rows,mutated)["models"]
        self.assertNotEqual(models["ewma"]["receipt_sha256"],updated[0]["receipt_sha256"])
        self.assertEqual(models["cusum"],updated[1])
        self.assertNotEqual(updated[0]["input_sha256"],_diagnostics(self.rows[::-1],mutated)["models"][0]["input_sha256"])

    def test_rejected_budget_and_invalid_input_never_expose_arbitrary_configuration(self):
        self.assertEqual([], _diagnostics(self.rows,{"enabled":False})["models"])
        result=_diagnostics(self.rows,{"max_items":3,"disabled_algorithms":["cusum"]})
        self.assertEqual(["ewma","isolation_forest"],[v["id"] for v in result["models"]])
        for record in result["models"]:
            self.assertEqual("unavailable",record["status"])
            self.assertEqual({"max_items":3},record["parameters"])
            self.assertNotIn("scores_sha256",record)
            self.assertEqual(64,len(record["receipt_sha256"]))
        result=_diagnostics(self.rows,{"algorithm_parameters":{"ewma":{"alpha":"private-token-here"}}})
        self.assertEqual("unavailable",result["models"][0]["status"])
        self.assertNotIn("private-token-here",json.dumps(result))
