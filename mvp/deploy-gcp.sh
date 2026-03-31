#!/bin/bash
# Eagles Den — Google Cloud Run Deployment Script
# Run once to set up, then push to git for auto-deploys via Cloud Build trigger.
#
# Prerequisites:
#   brew install google-cloud-sdk
#   gcloud auth login
#   gcloud config set project YOUR_PROJECT_ID

set -e

PROJECT_ID=$(gcloud config get-value project)
REGION="us-central1"
SERVICE="eagles-den"

echo "🦅 Deploying Eagles Den to Cloud Run"
echo "   Project: $PROJECT_ID"
echo "   Region:  $REGION"
echo ""

# 1. Enable required APIs
echo "▶ Enabling APIs..."
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  secretmanager.googleapis.com \
  containerregistry.googleapis.com \
  --quiet

# 2. Store secrets in Secret Manager (run once — edit values before running)
echo "▶ Creating secrets in Secret Manager..."
create_secret() {
  local name=$1 value=$2
  if gcloud secrets describe "$name" --quiet 2>/dev/null; then
    echo "   $name already exists — skipping"
  else
    echo -n "$value" | gcloud secrets create "$name" --data-file=- --quiet
    echo "   ✅ $name created"
  fi
}

# EDIT THESE VALUES before running:
create_secret "eagles-den-jwt-secret"        "$(grep BFX_JWT_SECRET ../.env | cut -d= -f2)"
create_secret "eagles-den-openai-key"        "$(grep OPENAI_API_KEY ../.env | cut -d= -f2)"
create_secret "eagles-den-gemini-key"        "$(grep GEMINI_API_KEY ../.env | cut -d= -f2)"
create_secret "eagles-den-claude-key"        "$(grep ANTHROPIC_API_KEY ../.env | cut -d= -f2)"
create_secret "eagles-den-grok-key"          "$(grep GROK_API_KEY ../.env | cut -d= -f2)"
create_secret "eagles-den-telegram-token"    "$(grep TELEGRAM_BOT_TOKEN ../.env | cut -d= -f2)"
create_secret "eagles-den-paystack-secret"   "$(grep PAYSTACK_SECRET_KEY ../.env | cut -d= -f2)"
create_secret "eagles-den-paystack-public"   "$(grep PAYSTACK_PUBLIC_KEY ../.env | cut -d= -f2)"

# 3. Grant Cloud Run access to secrets
echo "▶ Granting Secret Manager access..."
PROJECT_NUMBER=$(gcloud projects describe $PROJECT_ID --format='value(projectNumber)')
gcloud projects add-iam-policy-binding $PROJECT_ID \
  --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor" \
  --quiet

# 4. Build & deploy
echo "▶ Building and deploying..."
gcloud builds submit --config cloudbuild.yaml .

echo ""
echo "✅ Deployment complete!"
echo "   URL: https://$(gcloud run services describe $SERVICE --region=$REGION --format='value(status.url)' | sed 's|https://||')"
