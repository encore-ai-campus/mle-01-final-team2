# 저장소 루트에서 빌드: docker build -f api/Dockerfile -t jiwongak-api .
# 실행 대상: AWS CPU 서버(팀 결정). 같은 이미지를 로컬 PC에서도 돌릴 수 있다(Plan B).
# 로컬 구성(API + vLLM 대역 서버): docker compose -f deploy/docker-compose.yml up --build
# 판정 데이터(data/)는 이미지에 넣지 않고 실행할 때 붙인다. Neo4j·Supabase에서 읽도록 바꿀지는 미정이다.
# 비밀 값은 이미지에 넣지 않고 실행할 때 환경변수로 준다: docker run --env-file .env -p 8000:8000 jiwongak-api
# 첨부 추출용 kordoc(노드 패키지, MIT). 일일 파이프라인(첨부·양식)과 API(신청 양식 올리기·원본 양식에 채우기)가 쓴다(tools/kordoc_extract.py). 버전은 tools/kordoc/package-lock.json
FROM node:22-bookworm-slim AS kordoc
WORKDIR /opt/kordoc
COPY tools/kordoc/package.json tools/kordoc/package-lock.json ./
# CPU 추론만 쓴다: onnxruntime의 CUDA·TensorRT 공급자(약 280MB)와 다른 운영체제 바이너리를 지운다
RUN npm ci --omit=dev --no-audit --no-fund  && cd node_modules/onnxruntime-node/bin/napi-v6  && rm -rf darwin win32 linux/arm64 linux/x64/libonnxruntime_providers_cuda.so linux/x64/libonnxruntime_providers_tensorrt.so

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.lock.txt requirements-pipeline.txt ./
RUN pip install --no-cache-dir -r requirements.lock.txt -r requirements-pipeline.txt

COPY --from=kordoc /usr/local/bin/node /usr/local/bin/node
COPY --from=kordoc /opt/kordoc /opt/kordoc
ENV KORDOC_BIN=/opt/kordoc/node_modules/.bin/kordoc KORDOC_MODEL_CACHE=/opt/kordoc/models
# OCR 모델(PP-OCRv5 한국어 ~33MB)을 빌드 때 받아 둔다. 실행 때는 내려받지 않는다(파이프라인 컨테이너는 매번 새로 뜬다)
RUN python -c "import pymupdf; d = pymupdf.open(); p = d.new_page(); p.insert_text((40, 80), 'kordoc OCR warmup 2026', fontsize=28); p.get_pixmap(dpi=150).save('/tmp/w.png')" \
 && "$KORDOC_BIN" /tmp/w.png -o /tmp/w.md --silent && test -s /tmp/w.md && ls /opt/kordoc/models \
 && rm -f /tmp/w.png /tmp/w.md

COPY api/ api/
COPY agent/ agent/
COPY config/ config/
# 도구 전체: 일일 데이터 파이프라인(tools/pipeline, 수집·정리·적재)이 같은 이미지로 돈다(deploy/aws/pipeline.sh)
COPY tools/ tools/

RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
