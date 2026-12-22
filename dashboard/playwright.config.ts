import { defineConfig } from "@playwright/test";
const token = "local-synthetic-test-only-0123456789";
const python = process.env.VISIONAUDIT_TEST_PYTHON || "../.venv/bin/python";
const chromium = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;
export default defineConfig({
  testDir:"./tests",testMatch:"**/*.spec.ts",timeout:60000,workers:1,
  use:{baseURL:"http://127.0.0.1:3317",browserName:"chromium",headless:true,
    launchOptions:chromium?{executablePath:chromium,args:["--no-sandbox"]}:{}},
  webServer:[
    {command:python+" tests/backend_fixture.py",url:"http://127.0.0.1:8317/health",
      env:{VISIONAUDIT_TOKEN:token,VISIONAUDIT_TEST_PORT:"8317"},reuseExistingServer:false,timeout:30000},
    {command:"npm run start -- --port 3317",url:"http://127.0.0.1:3317",
      env:{VISIONAUDIT_TOKEN:token,VISIONAUDIT_BACKEND_URL:"http://127.0.0.1:8317",VISIONAUDIT_DASHBOARD_PORT:"3317",NEXT_TELEMETRY_DISABLED:"1"},
      reuseExistingServer:false,timeout:30000},
  ],
});
