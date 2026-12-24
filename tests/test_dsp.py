import unittest
import numpy as np
from desk_stereo.dsp import Processor

class DSPTests(unittest.TestCase):
    def processor(self, **settings):
        p = Processor()
        p.configure(dict(master=1, **settings))
        return p

    def test_identity_and_channels(self):
        x = np.random.default_rng(2).uniform(-.4, .4, (2000,2))
        np.testing.assert_allclose(self.processor().process(x), x, atol=1e-7)
        x[:,1] = 0
        self.assertEqual(np.max(np.abs(self.processor().process(x)[:,1])), 0)

    def test_mid_side(self):
        x = np.random.default_rng(3).uniform(-.4,.4,(1000,2))
        np.testing.assert_allclose(self.processor(width=0).process(x)[:,0], x.mean(axis=1), atol=1e-7)
        np.testing.assert_allclose(self.processor(peek=True).process(x)[:,0], (x[:,0]-x[:,1])/2, atol=1e-7)
        x[:,1] = x[:,0]
        self.assertEqual(np.max(np.abs(self.processor(peek=True).process(x))), 0)

    def test_actual_delay_across_blocks(self):
        p = self.processor(left={'delay_ms': 12.5})
        x = np.zeros((2000,2)); x[10] = .5
        y = np.vstack([p.process(block) for block in np.array_split(x, 10)])
        self.assertEqual(np.argmax(y[:,0])-np.argmax(y[:,1]), 600)

    def test_flat_eq(self):
        x = np.random.default_rng(3).uniform(-.3,.3,(2000,2))
        p = self.processor(left={'eq':[{'frequency':1000,'gain_db':0,'q':1}]})
        np.testing.assert_allclose(p.process(x), x, atol=1e-7)

    def test_master_preserves_balance(self):
        p = self.processor(left={'gain_db':-6})
        y = p.process(np.ones((1000,2))*.2)
        self.assertAlmostEqual(y[-1,0]/y[-1,1], 10**(-6/20), places=6)

    def test_headroom_warning(self):
        p = self.processor(left={'eq':[{'frequency':1000,'gain_db':8,'q':1}]})
        p.process(np.zeros((10,2)))
        self.assertTrue(p.status['risk'])
