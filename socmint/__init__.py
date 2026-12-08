import os as _os

# OpenBLAS (used by NumPy/SciPy) reserves a memory buffer per CPU thread at import time. On a 16-thread
# laptop with little free memory this alone can make imports fail; our matrices are small, so one thread
# is enough. Set before NumPy is imported anywhere in the package. Override via the environment if needed.
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    _os.environ.setdefault(_v, "1")

__version__ = "1.0.0"
