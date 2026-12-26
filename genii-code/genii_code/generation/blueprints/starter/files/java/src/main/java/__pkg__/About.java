package @{pkg};

public final class About {
    private About() {}

    /** Name and version, used by the smoke test. */
    public static String about() {
        return "@{dist} 0.1.0";
    }
}
