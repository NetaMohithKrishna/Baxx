import os
import warnings

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
warnings.filterwarnings(
    "ignore",
    message=r".*Transformers < 5\.6 is deprecated in PEFT.*",
    category=FutureWarning,
)

