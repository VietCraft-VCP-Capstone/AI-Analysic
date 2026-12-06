FROM python:3.12-slim

WORKDIR /app

# Install system compiler tools for packages requiring compiling
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir torch==2.14.1 torchvision==0.29.1 --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .

# Install requirements (using --no-cache-dir to decrease image size)
RUN pip install --no-cache-dir -r requirements.txt

ENV LI_MODEL_DIR=/opt/vietcraft-li/siglip2-base-patch16-224
COPY app/core/f29/paths.py app/core/f29/
COPY app/core/f29/shared/embedder.py app/core/f29/shared/
COPY scripts/siglip/fetch_models.py scripts/siglip/
RUN python -m scripts.siglip.fetch_models

# Model tách nền phôi cho mockup POD (BiRefNet-lite, MIT)
ENV SEG_MODEL_DIR=/opt/vietcraft-seg
COPY app/services/segment_service.py app/services/
COPY scripts/seg/ scripts/seg/
RUN python -m scripts.seg.fetch_model

# Mô hình đọc chữ CCCD (EasyOCR, tiếng Việt + Anh): tải sẵn lúc build, không để lần quét đầu tiên mới tải
# (khi đó vượt 30 giây chờ của backend nên báo lỗi quét sau mỗi lần deploy)
RUN python -c "import easyocr; easyocr.Reader(['vi', 'en'], gpu=False)"

COPY . .

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
