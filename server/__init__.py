"""hf-console server package.

NOTE: transfer acceleration env must be set before huggingface_hub resolves its
constants, so it happens here — this __init__ always executes first when any
server.* submodule is imported.

huggingface_hub 2.x deprecated hf_transfer in favor of Xet
(HF_XET_HIGH_PERFORMANCE=1); verified against hf_hub 2.5.0.
"""

import os

os.environ.setdefault("HF_XET_HIGH_PERFORMANCE", "1")
