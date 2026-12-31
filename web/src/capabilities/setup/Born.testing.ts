// The date of birth is three boxes (decided 23 Dec): day, month and year in the pack's date order.
import type { UserEvent } from "@testing-library/user-event";

export const bornPart = (part: "day" | "month" | "year") => document.querySelector<HTMLInputElement>(`input[name="subject_born_${part}"]`)!;
export const bornValues = () => [bornPart("day").value, bornPart("month").value, bornPart("year").value];
export async function typeBorn(user: UserEvent, day: string, month: string, year: string) {
  await user.type(bornPart("day"), day);
  await user.type(bornPart("month"), month);
  await user.type(bornPart("year"), year);
}
