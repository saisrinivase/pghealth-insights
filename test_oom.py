import unittest
from oom import sample_rows, analyze, group_sample, budget, sample_sql, GIB

class OOMTests(unittest.TestCase):
    def setUp(self):
        v=sample_rows();self.meta=v[0];self.events=v[1:]
    def test_rank_parallel_group(self):
        report=analyze(self.meta,self.events,"2026-12-23T19:02:30Z",4101)
        top=report["candidates"][0]
        self.assertEqual(top["query_id"],"991992")
        self.assertEqual(top["pids"],[4101,4102,4103])
        self.assertGreater(top["peak_bytes"],12*GIB-100000000)
        self.assertEqual(top["evidence"],"PID overlap near incident")
    def test_idle_not_attributed(self):
        groups=group_sample(self.events[0])
        self.assertFalse(any(g["leader_pid"]==7301 for g in groups.values()))
    def test_pid_not_proof(self):
        r=analyze(self.meta,self.events,"2026-12-23T19:02:30Z",99999)
        self.assertFalse(any(c["evidence"]=="PID overlap near incident" for c in r["candidates"]))
    def test_wrong_instance_metrics(self):
        r=analyze(self.meta,self.events,metrics=[dict(instance="other",time="2026-12-23T19:00:00Z")])
        self.assertEqual(r["metrics"],[])
    def test_budget(self):
        self.assertEqual(budget(128,2,300,2,1,1)["modeled_operation_memory_gib"],150)
        self.assertEqual(budget(512,2,300,2,1,1)["modeled_operation_memory_gib"],600)
        self.assertEqual(budget(128,2,300,2,1,3)["modeled_operation_memory_gib"],450)
    def test_reused_pid_separate(self):
        s=self.events[0].copy();s["rows"]=[r.copy() for r in s["rows"]]
        s["time"]="2026-12-23T19:00:15Z"
        # new execution, same PID
        for r in s["rows"]:
            if r["pid"]==4101: r["query_start"]="2026-12-23T19:00:10Z"
        rep=analyze(self.meta,[self.events[0],s])
        self.assertEqual(sum(c["query_id"]=="991992" for c in rep["candidates"]),2)
    def test_no_memory_fallback(self):
        s=self.events[0].copy();s["memory_available"]=False
        rep=analyze(self.meta,[s])
        self.assertEqual(rep["memory_samples"],0)
        self.assertEqual(rep["candidates"],[])
        self.assertNotIn("aurora_stat_memctx_usage",sample_sql(False,2500))
    def test_truncated_sample(self):
        s=self.events[0].copy();s["visible_rows"]=9000
        self.assertEqual(analyze(self.meta,[s])["truncated_samples"],1)
if __name__=="__main__": unittest.main()
