#!/bin/bash
# Builds the Docker image and publishes it on Docker Hub. Run "docker login" first.

IMAGE="eduardosilva/boardtiller"
CONTEXT="containers/web"
PLATFORMS="linux/amd64,linux/arm64"
SEPARATOR="=================================================================="

cd "$(dirname "$0")" || exit 1

# Tag
echo ""
echo "$SEPARATOR"
echo "  Tag:"
echo "  1) latest  (default)"
echo "  2) testing"
echo "$SEPARATOR"
printf "Choice [1]: "
read -r choice
case "$choice" in
  ""|1) TAG="latest" ;;
  2) TAG="testing" ;;
  *) echo "Invalid choice." && exit 1 ;;
esac

# Confirmation
echo ""
echo "$SEPARATOR"
echo "  Image    : $IMAGE:$TAG"
echo "  Platforms: $PLATFORMS"
echo "$SEPARATOR"
printf "Confirm? [y/N]: "
read -r answer
case "$answer" in
  [yY]*) ;;
  *) echo "Canceled." && exit 0 ;;
esac

# Optional cleanup. Docker asks for its own confirmation, and the build continues if the answer is no.
echo ""
echo "$SEPARATOR"
echo "Cleaning up Docker (optional)..."
docker system prune -a

# Builder
echo "$SEPARATOR"
if [ "$(uname)" = "Linux" ]; then
  echo "Setting up QEMU for ARM emulation..."
  docker run --rm --privileged multiarch/qemu-user-static --reset -p yes || exit 1
  docker buildx rm multi-builder 2>/dev/null
  docker buildx create --name multi-builder --use || exit 1
else
  # Docker Desktop already builds for other platforms.
  docker buildx use "$(docker context show)" || exit 1
fi

# Build and publish
echo "$SEPARATOR"
echo "Building and publishing $IMAGE:$TAG..."
if ! docker buildx build --platform "$PLATFORMS" -t "$IMAGE:$TAG" --push "$CONTEXT"; then
  echo "Could not build or publish $IMAGE:$TAG."
  exit 1
fi

echo ""
echo "$SEPARATOR"
echo "Published: $IMAGE:$TAG"
