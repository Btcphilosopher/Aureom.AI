package.path = arg[0]:match("^(.*/)") .. "?.lua;" .. package.path
local about = require("about")
print("1..1")
local ok = about.about() == "@{dist} 0.1.0"
print((ok and "ok" or "not ok") .. " 1 - about names the project")
os.exit(ok and 0 or 1)
