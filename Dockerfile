# Stage 1: Build the client
FROM node:22-slim as client
WORKDIR /app/client
COPY client/package*.json ./
RUN npm install
COPY client/ ./
RUN npm run build


# Stage 2: Build the server
FROM python:3.12-slim as server
WORKDIR /app

# System deps: audio libs + libpq-dev for asyncpg + openssl for self-signed TLS cert
RUN apt-get update && apt-get install -y \
    build-essential \
    libjpeg-dev \
    zlib1g-dev \
    libsndfile1-dev \
    libpq-dev \
    openssl \
    && rm -rf /var/lib/apt/lists/*

# Generate a self-signed TLS certificate so the app can serve HTTPS
# (Required for browser microphone access via getUserMedia / mediaDevices)
RUN mkdir -p /app/ssl && openssl req -x509 -newkey rsa:2048 \
    -keyout /app/ssl/key.pem \
    -out /app/ssl/cert.pem \
    -days 3650 -nodes \
    -subj "/CN=voicebot"

COPY server/requirements.in .
RUN pip install --no-cache-dir -r requirements.in
COPY server/ .
COPY --from=client /app/client/dist ./client/dist

# Expose the port the app runs on
EXPOSE 7860

# Set the entrypoint for Google Cloud Buildpacks
ENV GOOGLE_ENTRYPOINT="python server.py"

# Run the application
CMD ["python", "server.py"]
