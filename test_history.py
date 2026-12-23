import copy,unittest
from history import demo,interval,regression,delta,section_sql,render
class IntervalTests(unittest.TestCase):
    def setUp(self):self.a,self.b,self.c=demo()
    def test_regression(self):
        base=interval(self.a,self.b);cur=interval(self.b,self.c)
        self.assertEqual(regression(base,cur)[0]["ratio"],11.5)
        self.assertAlmostEqual(cur["rates"]["database"]["transactions_per_second"],100.0333)
    def test_reset(self):
        c=copy.deepcopy(self.c);c["sections"]["statements"]["rows"][0]["stats_since"]="reset"
        self.assertEqual(interval(self.b,c)["queries"],[])
    def test_global_reset(self):
        c=copy.deepcopy(self.c);c["sections"]["statement_reset"]["rows"][0]["stats_reset"]="reset"
        self.assertEqual(interval(self.b,c)["queries"],[])
    def test_identity(self):
        c=copy.deepcopy(self.c);c["metadata"]["reader"]=True
        with self.assertRaises(ValueError):interval(self.b,c)
    def test_null_reset_and_negative(self):
        self.assertIsNone(delta({"stats_reset":None,"x":10},{"stats_reset":None,"x":20},["x"]))
        self.assertIsNone(delta({"stats_reset":"a","x":10},{"stats_reset":"a","x":2},["x"]))
    def test_actual_peaks_no_deltas(self):
        r=interval(self.b,self.c)
        self.assertEqual(r["statement_peaks"][0]["max_exec_peakmem"],3*1024**3)
    def test_query_no_text(self):
        s=section_sql("aurora_plans",{},100)
        self.assertIn("aurora_stat_plans(false)",s)
        self.assertNotIn("explain_plan",s)
    def test_interval_overlap_rejected(self):
        base=interval(self.a,self.c)
        with self.assertRaises(ValueError):regression(base,interval(self.b,self.c))
    def test_render(self):
        r=interval(self.b,self.c);p=render({"current":r,"regressions":[]})
        self.assertIn("Aurora statement peak memory",p)
        self.assertIn("DEMO",p)
if __name__=="__main__":unittest.main()
