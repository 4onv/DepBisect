"""Demonstrate a regression caused by the interaction of two upgraded deps."""
import dbdemo_alpha
import dbdemo_beta
import dbdemo_gamma
import dbdemo_delta
import dbdemo_epsilon
import dbdemo_zeta

if dbdemo_alpha.__version__ == "2.0" and dbdemo_beta.__version__ == "2.0":
    raise SystemExit(1)
raise SystemExit(0)
