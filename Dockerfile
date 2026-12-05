FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py tools.py twilio.min.js ./
ENV PORT=7860
EXPOSE 7860
CMD ["python", "main.py"]
