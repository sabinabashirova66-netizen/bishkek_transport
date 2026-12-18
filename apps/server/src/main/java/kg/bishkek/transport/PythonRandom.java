package kg.bishkek.transport;

import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

/** CPython's Random string seeding and MT19937 bit extraction preserve saved manifests. */
final class PythonRandom {
    private final int[] state = new int[624];
    private int cursor = state.length;

    PythonRandom(String seed) {
        byte[] text = seed.getBytes(StandardCharsets.UTF_8);
        byte[] hash = Json.digest("SHA-512", text);
        byte[] combined = Arrays.copyOf(text, text.length + hash.length);
        System.arraycopy(hash, 0, combined, text.length, hash.length);
        BigInteger seedNumber = new BigInteger(1, combined);
        int[] key = new int[Math.max(1, (seedNumber.bitLength() + 31) / 32)];
        for (int i = 0; i < key.length; i++) {
            key[i] = seedNumber.intValue();
            seedNumber = seedNumber.shiftRight(32);
        }
        initialize(key);
    }

    private void initialize(int[] key) {
        state[0] = 19650218;
        for (int i = 1; i < state.length; i++) {
            state[i] = 1812433253 * (state[i - 1] ^ (state[i - 1] >>> 30)) + i;
        }
        int i = 1;
        int j = 0;
        for (int round = Math.max(state.length, key.length); round > 0; round--) {
            state[i] = (state[i] ^ ((state[i - 1] ^ (state[i - 1] >>> 30)) * 1664525)) + key[j] + j;
            if (++i == state.length) {
                state[0] = state[i - 1];
                i = 1;
            }
            if (++j == key.length) j = 0;
        }
        for (int round = state.length - 1; round > 0; round--) {
            state[i] = (state[i] ^ ((state[i - 1] ^ (state[i - 1] >>> 30)) * 1566083941)) - i;
            if (++i == state.length) {
                state[0] = state[i - 1];
                i = 1;
            }
        }
        state[0] = 0x80000000;
    }

    private int bits() {
        if (cursor == state.length) {
            for (int i = 0; i < state.length; i++) {
                int pair = (state[i] & 0x80000000) | (state[(i + 1) % state.length] & 0x7fffffff);
                state[i] = state[(i + 397) % state.length] ^ (pair >>> 1)
                        ^ ((pair & 1) == 0 ? 0 : 0x9908b0df);
            }
            cursor = 0;
        }
        int value = state[cursor++];
        value ^= value >>> 11;
        value ^= (value << 7) & 0x9d2c5680;
        value ^= (value << 15) & 0xefc60000;
        return value ^ (value >>> 18);
    }

    double nextDouble() {
        long high = bits() >>> 5;
        int low = bits() >>> 6;
        return (high * 67108864.0 + low) / 9007199254740992.0;
    }

    int below(int bound) {
        int width = 32 - Integer.numberOfLeadingZeros(bound);
        int value;
        do {
            value = bits() >>> (32 - width);
        } while (value >= bound);
        return value;
    }
}
