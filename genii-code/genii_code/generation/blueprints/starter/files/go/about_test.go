package @{pkg}

import "testing"

func TestAboutNamesTheProject(t *testing.T) {
	if got := About(); got != "@{dist} 0.1.0" {
		t.Fatalf("unexpected About(): %q", got)
	}
}
