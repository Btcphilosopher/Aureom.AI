# frozen_string_literal: true

require_relative "../lib/about"

puts "1..1"
ok = about == "@{dist} 0.1.0"
puts "#{ok ? "ok" : "not ok"} 1 - about names the project"
exit(ok ? 0 : 1)
