import { useEffect, useState } from "react";
import { t } from "../i18n";
import type { LoadClipImage } from "./clipPlacingContext";
import { cx } from "./cx";

/** The picture for a clip: `src` once loaded, `failed` if the API would not give it. */
export function useClipImage(clipId: string | null, loadImage: LoadClipImage): { src: string | null; failed: boolean } {
  const [state, setState] = useState<{ id: string | null; src: string | null; failed: boolean }>({ id: null, src: null, failed: false });
  useEffect(() => {
    if (clipId === null) return;
    let live = true;
    loadImage(clipId).then(
      (src) => live && setState({ id: clipId, src, failed: false }),
      () => live && setState({ id: clipId, src: null, failed: true }),
    );
    return () => {
      live = false;
    };
    // loadImage is the screen's function and may be a new one each render; the clip is what decides.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clipId]);
  const current = state.id === clipId;
  return { src: current ? state.src : null, failed: current && state.failed };
}

/** A clip's picture once loaded, a plain placeholder while it loads and plain words if it will not load. */
export function ClipPicture({ src, failed, alt, className }: { src: string | null; failed: boolean; alt: string; className?: string }) {
  if (failed) return <p className="av-clip-image__failed">{t("clips.image_failed")}</p>;
  if (!src) return <div className={cx("av-clip-image", "av-clip-image--loading", className)} role="img" aria-label={t("clips.image_loading")} />;
  return <img className={cx("av-clip-image", className)} src={src} alt={alt} />;
}

/** `ClipPicture` for a clip id: loads the picture itself. */
export function ClipImage({ clipId, loadImage, alt, className }: { clipId: string; loadImage: LoadClipImage; alt: string; className?: string }) {
  const { src, failed } = useClipImage(clipId, loadImage);
  return <ClipPicture src={src} failed={failed} alt={alt} className={className} />;
}
