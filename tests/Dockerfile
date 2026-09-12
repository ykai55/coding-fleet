FROM mcr.microsoft.com/playwright/python:v1.55.0-noble@sha256:640d578aae63cfb632461d1b0aecb01414e4e020864ac3dd45a868dc0eff3078
RUN pip install --no-cache-dir playwright==1.55.0 httpx==0.28.1 websockets==15.0.1 docker==7.1.0
WORKDIR /tests
ENTRYPOINT ["python", "-u", "/tests/acceptance.py"]
