import React, { useState } from "react";
import { Button, InlineNotification } from "@carbon/react";
import { Star, StarFilled } from "@carbon/icons-react";

export const RATING_COMMENT_MAX = 500;

/**
 * Weekly rating message shown inside the chat (1-3 stars + optional comment, Submit / Skip).
 * Pure presentational: the server decides whether it is shown (DigitalEmployeeContext) and validates everything again.
 * props: t(key, values) translator; onSubmit({stars, comment}) / onSkip() return Promise<{ok, message?}>.
 */
export default function WeeklyRatingCard({ t, onSubmit, onSkip }) {
  const [stars, setStars] = useState(0);
  const [hover, setHover] = useState(0);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [done, setDone] = useState("");

  const shown = hover || stars;

  const run = async (fn, doneKey) => {
    setBusy(true);
    setMessage("");
    try {
      const res = await fn();
      if (res && res.ok) {
        setDone(doneKey);
      } else {
        setMessage((res && res.message) || t("digitalEmployee.rating.error"));
      }
    } finally {
      setBusy(false);
    }
  };

  if (done) {
    return (
      <div
        className="de-msg de-msg--assistant de-rating"
        data-testid="de-rating-done"
      >
        <div className="de-msg-bubble">{t(done)}</div>
      </div>
    );
  }

  const submit = () => {
    if (!stars) {
      setMessage(t("digitalEmployee.rating.pickStars"));
      return;
    }
    run(
      () => onSubmit({ stars, comment: comment.trim() }),
      "digitalEmployee.rating.thanks",
    );
  };

  return (
    <div
      className="de-msg de-msg--assistant de-rating"
      data-testid="de-rating-card"
    >
      <div className="de-msg-bubble">
        <div className="de-rating-question" id="de-rating-question">
          {t("digitalEmployee.rating.question")}
        </div>
        <div
          className="de-rating-stars"
          role="radiogroup"
          aria-labelledby="de-rating-question"
          onMouseLeave={() => setHover(0)}
        >
          {[1, 2, 3].map((n) => (
            <button
              key={n}
              type="button"
              role="radio"
              aria-checked={stars === n}
              aria-label={t("digitalEmployee.rating.starLabel", { n })}
              className="de-rating-star"
              data-testid={`de-rating-star-${n}`}
              disabled={busy}
              onMouseEnter={() => setHover(n)}
              onClick={() => setStars(n)}
            >
              {n <= shown ? <StarFilled size={24} /> : <Star size={24} />}
            </button>
          ))}
        </div>
        <textarea
          className="de-rating-comment"
          aria-label={t("digitalEmployee.rating.commentLabel")}
          placeholder={t("digitalEmployee.rating.commentPlaceholder")}
          maxLength={RATING_COMMENT_MAX}
          rows={3}
          value={comment}
          disabled={busy}
          onChange={(e) => setComment(e.target.value)}
          data-testid="de-rating-comment"
        />
        <div className="de-rating-count">
          {comment.length}/{RATING_COMMENT_MAX}
        </div>
        {message && (
          <InlineNotification
            kind="error"
            lowContrast
            hideCloseButton
            title=""
            subtitle={message}
            data-testid="de-rating-error"
          />
        )}
        <div className="de-rating-actions">
          <Button
            kind="primary"
            size="sm"
            disabled={busy}
            onClick={submit}
            data-testid="de-rating-submit"
          >
            {t("digitalEmployee.rating.submit")}
          </Button>
          <Button
            kind="ghost"
            size="sm"
            disabled={busy}
            onClick={() =>
              run(() => onSkip(), "digitalEmployee.rating.skipped")
            }
            data-testid="de-rating-skip"
          >
            {t("digitalEmployee.rating.skip")}
          </Button>
        </div>
      </div>
    </div>
  );
}
