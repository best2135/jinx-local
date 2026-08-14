# GPU-enabled ComfyUI, built from source (no official Docker image exists).
#
# Base image ships a matching CUDA-build torch/torchvision/torchaudio, which
# avoids fighting ComfyUI's requirements.txt over a manual `--index-url`
# torch install. Pin this to whatever CUDA runtime your NVIDIA driver/toolkit
# actually supports — check `nvidia-smi` (CUDA Version column on the host)
# against available tags at https://hub.docker.com/r/pytorch/pytorch/tags
# before building; this default may need bumping.
ARG BASE_IMAGE=pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime
FROM ${BASE_IMAGE}

# Pinned to a specific commit, not `master` — reproducible builds. This is
# the exact commit this project's workflows (api/image_models.py,
# api/video_models.py) were verified against: v0.29.0, confirmed to include
# the WanImageToVideo/CreateVideo/SaveVideo stock nodes video gen needs.
ARG COMFYUI_REF=9cf91339b708a245762fa38ffeec9702b381e0db

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PIP_NO_CACHE_DIR=1
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends git curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/ComfyUI

RUN git clone https://github.com/comfyanonymous/ComfyUI.git . \
    && git checkout ${COMFYUI_REF}

# Base image already provides a CUDA-matched torch/torchvision/torchaudio —
# strip those lines from requirements.txt so pip doesn't try to reinstall a
# CPU-only build over them.
# torchsde is imported by comfy/k_diffusion/sampling.py but missing from this
# pinned commit's requirements.txt (upstream omission) — install explicitly.
RUN sed -i '/^torch/d' requirements.txt \
    && pip install -r requirements.txt torchsde

# Named volume mounts over this at runtime (see compose.yaml) — models are
# never baked into the image.
RUN mkdir -p models/checkpoints models/diffusion_models models/text_encoders \
    models/clip models/vae models/unet

EXPOSE 8188

# --listen 0.0.0.0 is required — ComfyUI defaults to 127.0.0.1-only, which
# the api container couldn't reach.
CMD ["python3", "main.py", "--listen", "0.0.0.0", "--port", "8188"]
