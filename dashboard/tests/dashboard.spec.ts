import {test,expect} from "@playwright/test";
import {readFile} from "node:fs/promises";
import path from "node:path";
const screenshots = process.env.VISIONAUDIT_SCREENSHOTS || "test-results";

test("real loopback dashboard audit, findings, report and responsive review",async({page},testInfo)=>{
  await page.setViewportSize({width:1440,height:1000});
  await page.goto("/");
  await expect(page.getByText("Connected",{exact:true})).toBeVisible();
  await page.getByRole("button",{name:"Collapse sidebar"}).click();
  await expect(page.getByRole("button",{name:"Expand sidebar"})).toBeVisible();
  await page.getByRole("button",{name:"Expand sidebar"}).click();
  await expect(page.getByText("No completed audit selected")).toBeVisible();
  await page.getByRole("navigation").getByRole("button",{name:"New Audit",exact:true}).click();
  await page.getByLabel("Dataset-relative path").fill("demo");
  await page.getByLabel("Object detection annotations").selectOption("yolo");
  await page.getByLabel("Class names file (optional)").fill("classes.txt");
  await page.getByRole("button",{name:"Run audit",exact:true}).click();
  await expect(page.getByText("Audit completed",{exact:true})).toBeVisible({timeout:30000});
  await expect(page.getByRole("heading",{name:"Audit results"})).toBeVisible();
  await expect(page.getByText("Incomplete analysis: observed results",{exact:false})).toBeVisible();
  await expect(page.getByRole("heading",{name:"Class object distribution"})).toBeVisible();
  await expect(page.getByText("person",{exact:true})).toBeVisible();
  await page.screenshot({path:path.join(screenshots,"VisionAudit-desktop.png"),fullPage:true});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.getByRole("navigation").getByRole("button",{name:"Image Integrity & Quality"}).click();
  await expect(page.getByText("Rows 1–25",{exact:false})).toBeVisible();
  await page.getByRole("button",{name:"Next page",exact:true}).first().click();
  await expect(page.getByText("Rows 26–",{exact:false})).toBeVisible();
  await page.getByLabel("Filter Status").selectOption("unreadable");
  await expect(page.getByText("images/train/corrupt.png",{exact:true})).toBeVisible();
  await page.getByLabel("Search Image records").fill("no-match");
  await page.getByRole("button",{name:"Search",exact:true}).first().click();
  await expect(page.getByText("No observed rows match this view.").first()).toBeVisible();
  for (const name of ["Duplicate Detection","Data Leakage","Annotation Validation","Dataset Statistics"]) {
    await page.getByRole("navigation").getByRole("button",{name,exact:true}).click();
    await expect(page.getByRole("heading",{name,exact:true})).toBeVisible();
  }
  await expect(page.getByRole("heading",{name:"Per-split class distribution"})).toBeVisible();
  await page.getByRole("navigation").getByRole("button",{name:"Reports",exact:true}).click();
  const downloadPromise=page.waitForEvent("download");
  await page.getByRole("button",{name:"Download JSON"}).click();
  const download=await downloadPromise;
  const output=testInfo.outputPath("audit.json");await download.saveAs(output);
  const report=JSON.parse(await readFile(output,"utf8"));
  expect(report.result.summary.image_candidates).toBe(31);
  expect(report.result.summary.unreadable).toBe(1);
  expect(report.result.duplicates.summary.exact_groups).toBe(1);
  expect(report.result.duplicates.summary.leakage_findings).toBeGreaterThanOrEqual(1);
  expect(report.result.annotations.summary.valid_records).toBe(2);
  await page.getByRole("navigation").getByRole("button",{name:"Overview",exact:true}).click();
  await page.setViewportSize({width:390,height:844});
  await expect(page.getByRole("button",{name:"Open navigation"})).toBeVisible();
  await page.getByRole("button",{name:"Open navigation"}).click();
  await expect(page.getByRole("navigation").getByRole("button",{name:"Settings"})).toBeVisible();
  await expect(page.getByRole("dialog",{name:"Main navigation"})).toBeVisible();
  await expect(page.getByRole("button",{name:"Close sidebar"})).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(page.getByRole("navigation").getByRole("button",{name:"Settings"})).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button",{name:"Close sidebar"})).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button",{name:"Open navigation"})).toBeFocused();
  await page.getByRole("button",{name:"Open navigation"}).click();
  await page.getByRole("navigation").getByRole("button",{name:"Overview",exact:true}).click();
  await expect(page.getByRole("heading",{name:"Overview",exact:true})).toBeVisible();
  await expect(page.getByText("person",{exact:true})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.screenshot({path:path.join(screenshots,"VisionAudit-mobile.png"),fullPage:true});
  await page.getByRole("button",{name:"Enable dark theme"}).click();
  await expect(page.locator("html")).toHaveClass("dark");
  const darkAction = page.getByRole("button", {name:"New audit",exact:true});
  await expect(darkAction).toBeVisible();
  await expect(darkAction).toHaveCSS("color","rgb(255, 255, 255)");
  // Allow the theme's paint and all local fonts to settle before capture.
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
  });
  await page.screenshot({path:path.join(screenshots,"VisionAudit-mobile-dark.png"),fullPage:true});
});

test("validation, empty and disconnected states; mocked network failure only",async({page})=>{
  await page.route("**/api/visionaudit/capabilities",r=>r.abort());
  await page.goto("/");
  await expect(page.getByText("Disconnected",{exact:true})).toBeVisible();
  await page.getByRole("navigation").getByRole("button",{name:"New Audit",exact:true}).click();
  await page.getByLabel("Dataset-relative path").fill("../outside");
  await page.getByRole("button",{name:"Run audit",exact:true}).click();
  await expect(page.getByRole("alert").filter({hasText:"dataset-relative path"})).toBeVisible();
  await page.getByLabel("Dataset-relative path").fill("missing");
  await page.getByRole("button",{name:"Run audit",exact:true}).click();
  await expect(page.getByRole("alert").filter({hasText:"Invalid configuration or dataset path"})).toBeVisible();
});

test("failed and expired job state, mocked responses",async({page})=>{
  const id="a".repeat(32);
  await page.route("**/api/visionaudit/audits",r=>r.fulfill({status:202,json:{audit_id:id,state:"queued",observed_files:0,stage:null,error:null}}));
  await page.route("**/api/visionaudit/audits/"+id,r=>r.fulfill({json:{audit_id:id,state:"failed",observed_files:2,stage:"scanning",error:"audit_failed"}}));
  await page.goto("/");
  await page.getByRole("navigation").getByRole("button",{name:"New Audit",exact:true}).click();
  await page.getByRole("button",{name:"Run audit",exact:true}).click();
  await expect(page.getByText("Audit failed.",{exact:false})).toBeVisible();
  await page.unroute("**/api/visionaudit/audits/"+id);
  await page.route("**/api/visionaudit/audits/"+id,r=>r.fulfill({status:404,json:{detail:"Audit not found"}}));
  await page.getByRole("navigation").getByRole("button",{name:"New Audit",exact:true}).click();
  await page.getByRole("button",{name:"Run audit",exact:true}).click();
  await expect(page.getByRole("alert").filter({hasText:"Audit expired"})).toBeVisible();
});
