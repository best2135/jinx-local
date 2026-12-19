export interface CropPixels {
  x: number;
  y: number;
  width: number;
  height: number;
}

const MAX_OUTPUT_SIZE = 1024;

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("couldn’t load the selected image"));
    image.src = src;
  });
}

export async function cropImageToBlob(
  imageSrc: string,
  cropPixels: CropPixels,
  mimeType = "image/webp",
  quality = 0.92,
): Promise<Blob> {
  const image = await loadImage(imageSrc);
  const outputSize = Math.max(1, Math.min(MAX_OUTPUT_SIZE, Math.round(cropPixels.width)));
  const canvas = document.createElement("canvas");
  canvas.width = outputSize;
  canvas.height = outputSize;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("this browser can’t crop images");
  ctx.drawImage(
    image,
    cropPixels.x,
    cropPixels.y,
    cropPixels.width,
    cropPixels.height,
    0,
    0,
    outputSize,
    outputSize,
  );
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => (blob ? resolve(blob) : reject(new Error("couldn’t encode the cropped image"))),
      mimeType,
      quality,
    );
  });
}
