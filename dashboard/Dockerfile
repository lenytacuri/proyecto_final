FROM python:3.11.14-slim-bookworm
RUN pip install --no-cache-dir streamlit==1.41.1
WORKDIR /app
COPY app.py .
CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.headless=true", "--browser.gatherUsageStats=false"]
