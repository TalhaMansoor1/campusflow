# CampusFlow - reproducible runtime image (Infrastructure as Code)
FROM python:3.12-slim
WORKDIR /app
COPY campusflow/ ./campusflow/
COPY tests/ ./tests/
COPY run_tests.py README.md ./
# No pip dependencies: Python standard library only.
RUN python3 -m compileall -q campusflow tests && python3 run_tests.py
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')" || exit 1
CMD ["python3", "-m", "campusflow", "serve", "--host", "0.0.0.0", "--port", "8000", "--seed", "--db", "/data/campusflow.db"]
