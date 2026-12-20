"""Set CSP_LAB_VIEW_URL and CSP_LAB_VIEW_PASSWORD before running."""
import math
import time
from csp_lab_view import Run

run = Run(project="Vision Demo", name="ResNet50", user="유정찬",
         upload_code=False,  # True로 바꾸면 같은 폴더의 모든 .py 파일을 공유합니다.
         entry_file=__file__,
         code_files=[],  # 예: ["config.yaml"]
         code_dirs=[],   # 예: ["models", "utils"]
         params={"lr": 0.001, "batch_size": 32})
for epoch in range(101):
    loss = math.exp(-epoch / 26)
    run.log(epoch, {"train/loss": loss, "test/loss": loss + 0.1,
                    "train/accuracy": 0.98 - 0.7 * loss,
                    "test/accuracy": 0.93 - 0.72 * loss})
    time.sleep(0.3)
run.finish()
