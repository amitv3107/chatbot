#!/usr/bin/env bash
# E-Commerce Voicebot — GKE Infrastructure Setup
# Run this once to provision all GCP resources.
# Prerequisites: gcloud CLI, authenticated with an account that has Owner/Editor role.
set -euo pipefail

PROJECT=voicebot-pipecat-007
REGION=us-central1
ZONE=us-central1-a
CLUSTER=voicebot-cluster
REPO=voicebot-repo
SA_NAME=voicebot-sa
SA_EMAIL="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"
DB_MASTER=voicebot-db
DB_REPLICA=voicebot-db-replica-us
KSA=voicebot-ksa          # Kubernetes Service Account
KNS=default               # Kubernetes namespace

echo "=== 1. Enable APIs ==="
gcloud services enable \
  container.googleapis.com \
  artifactregistry.googleapis.com \
  sqladmin.googleapis.com \
  secretmanager.googleapis.com \
  aiplatform.googleapis.com \
  speech.googleapis.com \
  texttospeech.googleapis.com \
  --project="${PROJECT}"

echo "=== 2. Artifact Registry ==="
gcloud artifacts repositories create "${REPO}" \
  --repository-format=docker \
  --location="${REGION}" \
  --project="${PROJECT}" \
  --quiet || echo "Repo may already exist — continuing."

echo "=== 3. GKE Standard Cluster ==="
gcloud container clusters create "${CLUSTER}" \
  --zone="${ZONE}" \
  --machine-type=n4-standard-4 \
  --num-nodes=2 \
  --min-nodes=1 \
  --max-nodes=5 \
  --enable-autoscaling \
  --workload-pool="${PROJECT}.svc.id.goog" \
  --project="${PROJECT}" || echo "Cluster may already exist — continuing."

echo "=== 4. Cloud SQL Read Replica (us-central1) ==="
# Note: the primary (voicebot-db) must already exist in asia-south1
gcloud sql instances create "${DB_REPLICA}" \
  --master-instance-name="${DB_MASTER}" \
  --region="${REGION}" \
  --tier=db-n1-standard-1 \
  --project="${PROJECT}" || echo "Replica may already exist — continuing."

echo "=== 5. GCP Service Account ==="
gcloud iam service-accounts create "${SA_NAME}" \
  --display-name="Voicebot GKE Service Account" \
  --project="${PROJECT}" || echo "SA may already exist — continuing."

echo "=== 6. IAM bindings ==="
for ROLE in \
  roles/cloudsql.client \
  roles/aiplatform.user \
  roles/secretmanager.secretAccessor; do
  gcloud projects add-iam-policy-binding "${PROJECT}" \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="${ROLE}" \
    --quiet
done

echo "=== 7. Workload Identity ==="
gcloud container clusters get-credentials "${CLUSTER}" \
  --zone="${ZONE}" --project="${PROJECT}"

kubectl create serviceaccount "${KSA}" --namespace="${KNS}" \
  --dry-run=client -o yaml | kubectl apply -f -

gcloud iam service-accounts add-iam-policy-binding "${SA_EMAIL}" \
  --member="serviceAccount:${PROJECT}.svc.id.goog[${KNS}/${KSA}]" \
  --role="roles/iam.workloadIdentityUser" \
  --quiet

kubectl annotate serviceaccount "${KSA}" \
  --namespace="${KNS}" \
  iam.gke.io/gcp-service-account="${SA_EMAIL}" \
  --overwrite

echo "=== 8. Secret Manager (DB password placeholder) ==="
# Replace <YOUR_DB_PASSWORD> with the actual postgres password before running.
# If using IAM auth (recommended), you can skip this step.
# echo -n "<YOUR_DB_PASSWORD>" | gcloud secrets create voicebot-db-password \
#   --data-file=- --project="${PROJECT}"

echo ""
echo "=== Infrastructure setup complete! ==="
echo ""
echo "Next steps:"
echo "  1. Build & push image:"
echo "     gcloud builds submit --tag ${REGION}-docker.pkg.dev/${PROJECT}/${REPO}/voicebot:latest ."
echo ""
echo "  2. Deploy to GKE:"
echo "     kubectl apply -f k8s/"
echo ""
echo "  3. Get external IP:"
echo "     kubectl get service voicebot-service"
