import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render } from "@testing-library/react";
import WeeklyRatingCard, {
  RATING_COMMENT_MAX,
} from "../components/WeeklyRatingCard";
import { DIGITAL_EMPLOYEE_MESSAGES } from "../i18n/messages";

const tFor = (loc) => (key, values) => {
  let s = DIGITAL_EMPLOYEE_MESSAGES[loc][key] ?? key;
  Object.entries(values || {}).forEach(([k, v]) => {
    s = s.replace(`{${k}}`, v);
  });
  return s;
};

afterEach(cleanup);

describe("WeeklyRatingCard", () => {
  it("shows the required question in zh-TW and English", () => {
    const zh = render(
      <WeeklyRatingCard
        t={tFor("zh-TW")}
        onSubmit={vi.fn()}
        onSkip={vi.fn()}
      />,
    );
    expect(zh.getByText("你對數位醫檢師本週整體表現的評價？")).toBeTruthy();
    expect(zh.getByText("送出")).toBeTruthy();
    expect(zh.getByText("略過")).toBeTruthy();
    zh.unmount();
    const en = render(
      <WeeklyRatingCard t={tFor("en")} onSubmit={vi.fn()} onSkip={vi.fn()} />,
    );
    expect(
      en.getByText(
        "How would you rate the Digital Lab Technologist's overall performance this week?",
      ),
    ).toBeTruthy();
    expect(en.getByText("Submit")).toBeTruthy();
    expect(en.getByText("Skip")).toBeTruthy();
  });

  it("offers exactly 3 stars and a comment limited to 500 characters", () => {
    const { getAllByRole, getByTestId } = render(
      <WeeklyRatingCard t={tFor("en")} onSubmit={vi.fn()} onSkip={vi.fn()} />,
    );
    expect(getAllByRole("radio")).toHaveLength(3);
    expect(RATING_COMMENT_MAX).toBe(500);
    expect(getByTestId("de-rating-comment").getAttribute("maxlength")).toBe(
      "500",
    );
  });

  it("submits the chosen stars and trimmed comment, then shows the thank-you", async () => {
    const onSubmit = vi.fn().mockResolvedValue({ ok: true });
    const { getByTestId, queryByTestId, findByTestId } = render(
      <WeeklyRatingCard t={tFor("en")} onSubmit={onSubmit} onSkip={vi.fn()} />,
    );
    fireEvent.click(getByTestId("de-rating-star-2"));
    fireEvent.change(getByTestId("de-rating-comment"), {
      target: { value: "  fast and clear  " },
    });
    fireEvent.click(getByTestId("de-rating-submit"));
    await findByTestId("de-rating-done");
    expect(onSubmit).toHaveBeenCalledWith({
      stars: 2,
      comment: "fast and clear",
    });
    expect(queryByTestId("de-rating-card")).toBeNull();
  });

  it("does not submit without stars", () => {
    const onSubmit = vi.fn();
    const { getByTestId } = render(
      <WeeklyRatingCard t={tFor("en")} onSubmit={onSubmit} onSkip={vi.fn()} />,
    );
    fireEvent.click(getByTestId("de-rating-submit"));
    expect(onSubmit).not.toHaveBeenCalled();
    expect(getByTestId("de-rating-error")).toBeTruthy();
  });

  it("skip calls onSkip and closes the card", async () => {
    const onSkip = vi.fn().mockResolvedValue({ ok: true });
    const onSubmit = vi.fn();
    const { findByTestId } = render(
      <WeeklyRatingCard
        t={tFor("zh-TW")}
        onSubmit={onSubmit}
        onSkip={onSkip}
      />,
    );
    fireEvent.click(await findByTestId("de-rating-skip"));
    await findByTestId("de-rating-done");
    expect(onSkip).toHaveBeenCalledTimes(1);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("keeps the card and shows the server message when the comment is rejected", async () => {
    const onSubmit = vi
      .fn()
      .mockResolvedValue({ ok: false, message: "意見未儲存" });
    const { getByTestId, queryByTestId, findByText } = render(
      <WeeklyRatingCard
        t={tFor("zh-TW")}
        onSubmit={onSubmit}
        onSkip={vi.fn()}
      />,
    );
    fireEvent.click(getByTestId("de-rating-star-3"));
    fireEvent.click(getByTestId("de-rating-submit"));
    await findByText("意見未儲存");
    expect(queryByTestId("de-rating-done")).toBeNull();
    expect(getByTestId("de-rating-card")).toBeTruthy();
  });
});

describe("rating i18n keys exist in en and zh-TW", () => {
  it("has the same rating keys in both locales", () => {
    const keys = (l) =>
      Object.keys(DIGITAL_EMPLOYEE_MESSAGES[l])
        .filter((k) => k.startsWith("digitalEmployee.rating."))
        .sort();
    expect(keys("en")).toEqual(keys("zh-TW"));
    expect(keys("en").length).toBeGreaterThanOrEqual(9);
  });
});
