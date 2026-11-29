import { describe, expect, it } from "vitest";
import { endFor, shiftMinutes } from "./hours";

describe("heures d'un shift (présence, pause, heures comptées)", () => {
  it("9 h – 18 h avec une heure de pause = 8 h comptées", () => {
    expect(shiftMinutes("09:00", "18:00", 60)).toEqual({ presence: 540, break: 60, counted: 480 });
  });
  it("journées de 8, 7 ou 6 h : fin calculée d'après la pause", () => {
    expect(endFor("09:00", 8, 60)).toBe("18:00");
    expect(endFor("09:00", 7, 60)).toBe("17:00");
    expect(endFor("09:00", 6, 30)).toBe("15:30");
    expect(shiftMinutes("09:00", endFor("09:00", 6, 30), 30).counted).toBe(360);
  });
  it("shift de nuit (passage de minuit)", () => {
    expect(shiftMinutes("22:00", "06:00", 60).counted).toBe(420);
  });
});
