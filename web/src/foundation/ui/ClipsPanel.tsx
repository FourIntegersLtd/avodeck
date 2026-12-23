// The clips tray beside the report text (decision 0040): one card for each clip, to drag into the text or to place
// with "Add to report". It must sit inside a ClipPlacingProvider. To put it beside the editor, give the screen two
// columns and a SplitDivider between them (the tray is the narrow one).
import { useDraggable } from "@dnd-kit/core";
import { useId } from "react";
import { t } from "../i18n";
import { Button } from "./Button";
import { ClipPicture, useClipImage } from "./ClipImage";
import { useClipPlacing } from "./ClipPlacing";
import type { ClipInfo, DragInfo, LoadClipImage } from "./clipPlacingContext";
import { cx } from "./cx";

export interface ClipsPanelProps {
  clips: readonly ClipInfo[];
  loadImage: LoadClipImage;
  className?: string;
}

export function ClipsPanel({ clips, loadImage, className }: ClipsPanelProps) {
  const headingId = useId();
  return (
    <section className={cx("av-clips", className)} aria-labelledby={headingId}>
      <h2 id={headingId} className="av-clips__title">
        {t("clips.panel_title")}
      </h2>
      {clips.length === 0 ? (
        <p className="av-clips__empty">{t("clips.panel_empty")}</p>
      ) : (
        <ul className="av-clips__list">
          {clips.map((clip) => (
            <ClipCard key={clip.id} clip={clip} loadImage={loadImage} />
          ))}
        </ul>
      )}
    </section>
  );
}

function ClipCard({ clip, loadImage }: { clip: ClipInfo; loadImage: LoadClipImage }) {
  const placing = useClipPlacing();
  const { src, failed } = useClipImage(clip.id, loadImage);
  const name = clip.label || t("clips.card_untitled");
  const data: DragInfo = { clipId: clip.id, src, name };
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, isDragging } = useDraggable({ id: `clip:${clip.id}`, data });
  const placed = placing.placedClipIds.has(clip.id);
  return (
    <li ref={setNodeRef} className={cx("av-clip-card", isDragging && "av-clip-card--dragging")}>
      <div ref={setActivatorNodeRef} className="av-clip-card__handle" {...attributes} {...listeners} aria-label={t("clips.drag_handle", { page: clip.pageNo })}>
        <ClipPicture src={src} failed={failed} alt={name} className="av-clip-card__thumb" />
      </div>
      <div className="av-clip-card__text">
        <span className="av-clip-card__page">{t("clips.card_page", { page: clip.pageNo })}</span>
        <span className="av-clip-card__name">{name}</span>
        {placed && <span className="av-clip-card__tag">{t("clips.in_report")}</span>}
      </div>
      <Button variant="secondary" aria-label={t(placed ? "clips.add_again_for" : "clips.add_to_report_for", { name })} onClick={() => placing.addToReport(clip.id)}>
        {t(placed ? "clips.add_again" : "clips.add_to_report")}
      </Button>
    </li>
  );
}
