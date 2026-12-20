#!/usr/bin/env bash
# One-shot deploy for Dadi Ki Diary. Idempotent - safe to re-run.
#
#   ./infra/deploy.sh            # public Function URL (judges can use it)
#   ./infra/deploy.sh --private  # Function URL requires AWS_IAM (SigV4) instead
#
# Creates: S3 bucket (Block Public Access ON), DynamoDB table, IAM role,
# two Lambdas, one Function URL.
set -euo pipefail

REGION="${REGION:-us-east-1}"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION" AWS_PAGER=""
export BEDROCK_ENDPOINT_STYLE="${BEDROCK_ENDPOINT_STYLE:-mantle}"
if [[ "$BEDROCK_ENDPOINT_STYLE" == runtime && -z "${BEDROCK_MODEL_ID:-}" ]]; then
  export BEDROCK_MODEL_ID=us.anthropic.claude-opus-5-5
fi
STACK="${STACK:-dadi}"
AUTH_TYPE="NONE"
[[ "${1:-}" == "--private" ]] && AUTH_TYPE="AWS_IAM"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text | tr -d '\r')"
[[ "$ACCOUNT" =~ ^[0-9]{12}$ ]] || { echo "Check your AWS sign-in." >&2; exit 1; }
BUCKET="${STACK}-media-${ACCOUNT}-${REGION}"
TABLE="${STACK}-jobs"
ROLE="${STACK}-lambda-role"
API_FN="${STACK}-api"
WORKER_FN="${STACK}-worker"

echo "account=${ACCOUNT} region=${REGION} bucket=${BUCKET} auth=${AUTH_TYPE}"
bash "$ROOT/backend/build.sh"

# ---------------------------------------------------------------- S3 bucket
if ! aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  if [[ "$REGION" == "us-east-1" ]]; then
    aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" >/dev/null
  else
    aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" \
      --create-bucket-configuration "LocationConstraint=$REGION" >/dev/null
  fi
fi

# All four Block Public Access settings on. Nothing here is ever world-readable;
# the browser reaches objects only through short-lived presigned URLs.
aws s3api put-public-access-block --bucket "$BUCKET" \
  --public-access-block-configuration \
  'BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true'

aws s3api put-bucket-encryption --bucket "$BUCKET" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

# Demo uploads are disposable - delete after a week so nothing lingers.
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" \
  --lifecycle-configuration '{"Rules":[{"ID":"expire-demo-uploads","Status":"Enabled",
    "Filter":{"Prefix":"jobs/"},"Expiration":{"Days":7}}]}'

# CORS lets the browser PUT to a presigned URL. It is not an access grant -
# a valid presignature is still required for every single object.
aws s3api put-bucket-cors --bucket "$BUCKET" --cors-configuration '{
  "CORSRules":[{"AllowedMethods":["PUT","GET"],"AllowedOrigins":["*"],
    "AllowedHeaders":["*"],"ExposeHeaders":["ETag"],"MaxAgeSeconds":3000}]}'

# ----------------------------------------------------------- DynamoDB table
if ! aws dynamodb describe-table --table-name "$TABLE" --region "$REGION" >/dev/null 2>&1; then
  aws dynamodb create-table --table-name "$TABLE" --region "$REGION" \
    --attribute-definitions AttributeName=jobId,AttributeType=S \
    --key-schema AttributeName=jobId,KeyType=HASH \
    --billing-mode PAY_PER_REQUEST >/dev/null
  aws dynamodb wait table-exists --table-name "$TABLE" --region "$REGION"
  aws dynamodb update-time-to-live --table-name "$TABLE" --region "$REGION" \
    --time-to-live-specification 'Enabled=true,AttributeName=ttl' >/dev/null
fi

# ----------------------------------------------------------------- IAM role
if ! aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam create-role --role-name "$ROLE" --assume-role-policy-document '{
    "Version":"2012-10-17","Statement":[{"Effect":"Allow",
      "Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  aws iam attach-role-policy --role-name "$ROLE" \
    --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
  echo "waiting 10s for IAM propagation"; sleep 10
fi

aws iam put-role-policy --role-name "$ROLE" --policy-name "${STACK}-inline" \
  --policy-document "{
  \"Version\":\"2012-10-17\",
  \"Statement\":[
    {\"Effect\":\"Allow\",\"Action\":[\"s3:GetObject\",\"s3:PutObject\"],
     \"Resource\":\"arn:aws:s3:::${BUCKET}/jobs/*\"},
    {\"Effect\":\"Allow\",\"Action\":[\"dynamodb:GetItem\",\"dynamodb:PutItem\",\"dynamodb:UpdateItem\"],
     \"Resource\":\"arn:aws:dynamodb:${REGION}:${ACCOUNT}:table/${TABLE}\"},
    {\"Effect\":\"Allow\",\"Action\":[\"transcribe:StartTranscriptionJob\",\"transcribe:GetTranscriptionJob\"],
     \"Resource\":\"*\"},
    {\"Effect\":\"Allow\",\"Action\":[\"bedrock:InvokeModel\",\"bedrock-mantle:CreateInference\"],
     \"Resource\":\"*\"},
    {\"Effect\":\"Allow\",\"Action\":\"lambda:InvokeFunction\",
     \"Resource\":\"arn:aws:lambda:${REGION}:${ACCOUNT}:function:${WORKER_FN}\"}
  ]}"

ROLE_ARN="arn:aws:iam::${ACCOUNT}:role/${ROLE}"

# -------------------------------------------------------------- Lambda code

deploy_fn () {
  local name="$1" zip="$2" handler="$3" timeout="$4" memory="$5" env="$6" concurrency="$7"
  if aws lambda get-function --function-name "$name" --region "$REGION" >/dev/null 2>&1; then
    aws lambda update-function-code --function-name "$name" --region "$REGION" \
      --zip-file "fileb://$zip" >/dev/null
    aws lambda wait function-updated --function-name "$name" --region "$REGION"
    aws lambda update-function-configuration --function-name "$name" --region "$REGION" \
      --timeout "$timeout" --memory-size "$memory" --environment "$env" >/dev/null
  else
    aws lambda create-function --function-name "$name" --region "$REGION" \
      --runtime python3.12 --role "$ROLE_ARN" --handler "$handler" \
      --timeout "$timeout" --memory-size "$memory" --environment "$env" \
      --zip-file "fileb://$zip" >/dev/null
    aws lambda wait function-active-v2 --function-name "$name" --region "$REGION"
  fi
  aws lambda wait function-updated --function-name "$name" --region "$REGION"
  # Limits simultaneous runs, not total spend.
  aws lambda put-function-concurrency --function-name "$name" --region "$REGION" \
    --reserved-concurrent-executions "$concurrency" >/dev/null
}

WORKER_ENV="Variables={BUCKET=$BUCKET,TABLE=$TABLE,BEDROCK_MODEL_ID=${BEDROCK_MODEL_ID:-anthropic.claude-opus-5-5},BEDROCK_ENDPOINT_STYLE=${BEDROCK_ENDPOINT_STYLE:-mantle},FORCE_DEMO=${FORCE_DEMO:-0}}"
API_ENV="Variables={BUCKET=$BUCKET,TABLE=$TABLE,WORKER_FN=$WORKER_FN}"

deploy_fn "$WORKER_FN" backend/worker.zip worker.handler 900 2048 "$WORKER_ENV" 5
deploy_fn "$API_FN"    backend/api.zip    api.handler     30  512  "$API_ENV"    20

# -------------------------------------------------------------- Function URL
if ! aws lambda get-function-url-config --function-name "$API_FN" --region "$REGION" >/dev/null 2>&1; then
  aws lambda create-function-url-config --function-name "$API_FN" --region "$REGION" \
    --auth-type "$AUTH_TYPE" \
    --cors '{"AllowOrigins":["*"],"AllowMethods":["GET","POST"],"AllowHeaders":["content-type"],"MaxAge":3000}' >/dev/null
else
  aws lambda update-function-url-config --function-name "$API_FN" --region "$REGION" \
    --auth-type "$AUTH_TYPE" \
    --cors '{"AllowOrigins":["*"],"AllowMethods":["GET","POST"],"AllowHeaders":["content-type"],"MaxAge":3000}' >/dev/null
fi

url_permission() {
  local sid="$1" result
  shift
  if [[ "$AUTH_TYPE" == "NONE" ]]; then
    if ! result="$(aws lambda add-permission --function-name "$API_FN" --region "$REGION" \
      --statement-id "$sid" --principal '*' "$@" 2>&1)"; then
      [[ "$result" == *ResourceConflictException* ]] || { echo "$result" >&2; return 1; }
    fi
  elif ! result="$(aws lambda remove-permission --function-name "$API_FN" --region "$REGION" \
      --statement-id "$sid" 2>&1)"; then
    [[ "$result" == *ResourceNotFoundException* ]] || { echo "$result" >&2; return 1; }
  fi
}
url_permission public-url --action lambda:InvokeFunctionUrl --function-url-auth-type NONE
url_permission public-url-invoke --action lambda:InvokeFunction --invoked-via-function-url

API_URL="$(aws lambda get-function-url-config --function-name "$API_FN" \
  --region "$REGION" --query FunctionUrl --output text | tr -d '\r')"

echo
echo "=============================================="
echo " API URL: ${API_URL}"
echo "=============================================="
echo
if [[ "${PUBLISH_SITE:-0}" == 1 ]]; then
  echo "Checking the API and publishing the frontend to Amplify Hosting..."
else
  echo "Next:  echo \"VITE_API=${API_URL}\" > web/.env && (cd web && npm install && npm run build)"
fi
