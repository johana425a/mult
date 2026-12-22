import { expect, it } from "vitest";
import { objectiveLinkFromUrl } from "@/components/education/EducationStudio";

it("reads the objective a classroom lesson is made for from the Today link", () => {
  expect(
    objectiveLinkFromUrl("?mastery_path=biochem&objective=km&objective_name=Michaelis+constant&objective_workspace=ws-848"),
  ).toEqual({ pathId: "biochem", objectiveId: "km", objectiveName: "Michaelis constant", workspaceId: "ws-848" });
  expect(objectiveLinkFromUrl("?mastery_path=biochem&objective=km")).toEqual({
    pathId: "biochem",
    objectiveId: "km",
    objectiveName: "",
    workspaceId: "",
  });
});

it("ignores missing or malformed links instead of guessing", () => {
  expect(objectiveLinkFromUrl("")).toBeNull();
  expect(objectiveLinkFromUrl("?mastery_path=biochem")).toBeNull();
  expect(objectiveLinkFromUrl("?mastery_path=../x&objective=km")).toBeNull();
  expect(objectiveLinkFromUrl("?mastery_path=a&objective=b&objective_workspace=../ws")).toBeNull();
});
