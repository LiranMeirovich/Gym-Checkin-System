// Images staff upload (a doctor's note, the week's opening hours picture):
// shrunk in the browser before sending, so the upload is small and quick.
// The server checks and re-encodes whatever arrives anyway
// (app/core/doctor_notes.py, check_note_image).

// The server keeps an image at most this size on its longer side
// (`NOTE_MAX_SIDE`).
const NOTE_MAX_SIDE = 2500;

/** The image, upright and at most NOTE_MAX_SIDE on its longer side, as a
 * JPEG data URL. Throws if the browser can't read it as an image. */
export async function shrinkToJpeg(file: File): Promise<string> {
  const bitmap = await createImageBitmap(file, {
    imageOrientation: "from-image",
  });
  try {
    const scale = Math.min(
      1,
      NOTE_MAX_SIDE / Math.max(bitmap.width, bitmap.height),
    );
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    const context = canvas.getContext("2d");
    if (!context) throw new Error("no 2D canvas");
    // A PNG's transparent parts would turn black in a JPEG.
    context.fillStyle = "white";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", 0.85);
  } finally {
    bitmap.close();
  }
}
