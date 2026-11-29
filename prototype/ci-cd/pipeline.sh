#!/usr/bin/env bash
set -Eeuo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"
output="$root/reports/lab9-ci"
mkdir -p "$output"
scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT

stage() {
  printf '\n[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"
}

if [[ ${GITLAB_CI:-} == true ]]; then
  # A URL fica sem credenciais gravadas no clone. O job token só é lido pelo Git.
  cat > "$scratch/askpass" <<'ASKPASS'
#!/bin/sh
case "$1" in
  *Username*) printf '%s\n' gitlab-ci-token ;;
  *Password*) printf '%s\n' "$CI_JOB_TOKEN" ;;
esac
ASKPASS
  chmod 700 "$scratch/askpass"
fi

stage 'BUILD · OCR, Search e monólito'
if [[ -f .lab9-revision && ! -e .git ]]; then
  commit="$(< .lab9-revision)"
else
  commit="$(git rev-parse HEAD)"
fi
tag="$commit-${CI_JOB_ID:-local}"
while read -r service revision; do
  context="$scratch/$service"
  mkdir "$context"
  if [[ ${GITLAB_CI:-} == true ]]; then
    git -C "$context" init --quiet
    GIT_TERMINAL_PROMPT=0 GIT_ASKPASS="$scratch/askpass" LC_ALL=C \
      git -C "$context" fetch --quiet --depth=1 \
      "$CI_SERVER_URL/${CI_PROJECT_NAMESPACE}/$service.git" "$revision"
    git -C "$context" checkout --quiet --detach FETCH_HEAD
  else
    source_dir="${LAB9_SERVICE_ROOT:-$root/..}/$service"
    if [[ -f "$source_dir/.lab9-revision" && ! -e "$source_dir/.git" ]]; then
      if [[ "$(< "$source_dir/.lab9-revision")" != "$revision" ]]; then
        printf '%s não corresponde à revisão %s do lock.\n' "$source_dir" "$revision" >&2
        exit 1
      fi
      context="$source_dir"
    else
      git -C "$source_dir" archive "$revision" | tar -x -C "$context"
    fi
  fi
  printf '%s @ %s\n' "$service" "$revision"
  docker build --label "org.opencontainers.image.revision=$revision" -t "$service:$tag" "$context"
done < prototype/ci-cd/services.lock
docker build --label "org.opencontainers.image.revision=$commit" \
  --build-arg PAPERLESS_BASE_IMAGE=ghcr.io/paperless-ngx/paperless-ngx:3.2.1 \
  -f poc/acl/Dockerfile.paperless -t "paperless-lab9-web:$tag" .

export LAB9_WEB_IMAGE="paperless-lab9-web:$tag" LAB9_OCR_IMAGE="paperless-ocr-service:$tag"
export LAB9_SEARCH_IMAGE="paperless-search-service:$tag"
docker image ls --filter "reference=*:$tag" --format '{{.Repository}} {{.ID}}'

stage 'TESTES · Contrato e cenários do protótipo'
python3 -m venv "$scratch/venv"
"$scratch/venv/bin/pip" install --quiet -r prototype/ci-cd/contract-requirements.txt
PROTOTYPE_REPORT_DIR="$output/contract" "$scratch/venv/bin/python" prototype/run_all_tests.py

stage 'TESTES · Upload → OCR → indexação → busca via API'
export E2E_PREBUILT=1 E2E_MODES=modernized
scripts/test-e2e-upload-search.sh "$output/e2e"

registry="${LAB9_REGISTRY_PREFIX:-}"
if [[ ${GITLAB_CI:-} == true && ${CI_COMMIT_REF_PROTECTED:-} == true && -n ${CI_COMMIT_BRANCH:-} ]]; then
  registry="${CI_REGISTRY_IMAGE:?Habilite o Container Registry do projeto}/lab9"
  printf '%s' "$CI_REGISTRY_PASSWORD" | docker login -u "$CI_REGISTRY_USER" --password-stdin "$CI_REGISTRY"
fi

if [[ -n "$registry" ]]; then
  stage 'PUSH · Publicação das três imagens testadas'
  for variable in LAB9_OCR_IMAGE LAB9_SEARCH_IMAGE LAB9_WEB_IMAGE; do
    local_image="${!variable}"
    repository="$registry/${local_image%:*}"
    remote_image="$repository:$tag"
    docker tag "$local_image" "$remote_image"
    docker push "$remote_image"
    digest="$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$remote_image" \
      | awk -F@ -v repository="$repository" '$1 == repository { print; exit }')"
    [[ -n "$digest" ]]
    export "$variable=$digest"
  done

  stage 'DEPLOY · Pull por digest e validação em stack descartável'
  for image in "$LAB9_OCR_IMAGE" "$LAB9_SEARCH_IMAGE" "$LAB9_WEB_IMAGE"; do
    docker pull "$image"
  done
  scripts/test-e2e-upload-search.sh "$output/deploy"
else
  stage 'DEPLOY · Publicação disponível nas branches protegidas ou registro local'
fi

printf 'LAB9_WEB_IMAGE=%s\nLAB9_OCR_IMAGE=%s\nLAB9_SEARCH_IMAGE=%s\n' \
  "$LAB9_WEB_IMAGE" "$LAB9_OCR_IMAGE" "$LAB9_SEARCH_IMAGE" > "$scratch/images.env"
mv "$scratch/images.env" "$output/images.env"
stage 'Pipeline concluído'
