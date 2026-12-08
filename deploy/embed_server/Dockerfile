# CPU 임베딩 서버(OpenAI 호환 /v1/embeddings). 저장소 루트에서 빌드한다:
#   docker build -f deploy/embed_server/Dockerfile -t jiwongak-embed .
# 모델 파일은 이미지에 넣지 않고 /models/ft-nat에 읽기 전용으로 붙인다(비공개 모델이라 서버에 HF 토큰을 두지 않는다)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HOME=/tmp/hf
WORKDIR /app
RUN pip install --no-cache-dir torch==2.15.0 torchvision --index-url https://download.pytorch.org/whl/cpu
COPY deploy/embed_server/requirements.txt /tmp/req.txt
RUN pip install --no-cache-dir -r /tmp/req.txt
COPY deploy/__init__.py deploy/__init__.py
COPY deploy/embed_server/ deploy/embed_server/

RUN useradd --create-home --uid 10001 app
USER app
EXPOSE 8080
# 모델을 올리는 데 30~60초 걸린다
HEALTHCHECK --interval=15s --timeout=5s --start-period=120s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=4)"
CMD ["uvicorn", "deploy.embed_server.app:app", "--host", "0.0.0.0", "--port", "8080"]
