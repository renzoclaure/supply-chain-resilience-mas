# digital_twin/randomness.py

"""Independent, named random streams for reproducible physical inputs."""

import random

STREAM_VERSION = "supply-chain-v1"
STREAM_NAMES = ("supplier_alpha", "supplier_beta", "customer_arrivals", "customer_quantities")


def create_random_streams(seed):
    """Reproduce physical inputs without sharing draw order between entities.

    String seeds use Python's version-2 scheme, not process-dependent hash().
    Equal seeds require equal code and parameters for repeatable inputs. They
    do not make external language-model responses deterministic.
    """
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer.")
    return {name: random.Random(f"{STREAM_VERSION}:{seed}:{name}") for name in STREAM_NAMES}
