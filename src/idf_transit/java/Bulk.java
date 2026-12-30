import java.util.List;

import com.conveyal.r5.transit.PickDropType;
import com.conveyal.r5.transit.TripSchedule;

/**
 * Bulk copies out of R5's objects for idf_transit (jvm.bulk): one call per collection instead of one
 * Python-to-Java call per element (millions for the street geometries). Compiled at first use.
 */
public final class Bulk {
    private Bulk() {}

    /** Each array's length. */
    public static int[] lengths(List<int[]> arrays) {
        int[] out = new int[arrays.size()];
        for (int i = 0; i < out.length; i++) out[i] = arrays.get(i).length;
        return out;
    }

    /** The arrays end to end. */
    public static int[] concat(List<int[]> arrays) {
        long n = 0;
        for (int[] a : arrays) n += a.length;
        int[] out = new int[Math.toIntExact(n)];
        int k = 0;
        for (int[] a : arrays) {
            System.arraycopy(a, 0, out, k, a.length);
            k += a.length;
        }
        return out;
    }

    /** The trips' departures (or arrivals), trip after trip. */
    public static int[] times(List<TripSchedule> trips, boolean departures) {
        int n = 0;
        for (TripSchedule t : trips) n += (departures ? t.departures : t.arrivals).length;
        int[] out = new int[n];
        int k = 0;
        for (TripSchedule t : trips) {
            int[] a = departures ? t.departures : t.arrivals;
            System.arraycopy(a, 0, out, k, a.length);
            k += a.length;
        }
        return out;
    }

    /** True where a pick-up or drop-off is allowed (not NONE). */
    public static boolean[] allowed(PickDropType[] types) {
        boolean[] out = new boolean[types.length];
        for (int i = 0; i < types.length; i++) out[i] = types[i] != PickDropType.NONE;
        return out;
    }
}
