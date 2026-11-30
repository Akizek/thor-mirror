/*
 * Thor Mirror - MIT License, see LICENSE.
 * Portions adapted from scrcpy (the audio policy capture), Copyright (C) Genymobile and Romain Vimont,
 * licensed under the Apache License 2.0 (see licenses/scrcpy-Apache-2.0.txt).
 * Modified for Thor Mirror: own protocol, mix rules for games, error reporting.
 */
package com.thormirror;

import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Build;

import java.io.IOException;
import java.io.OutputStream;
import java.lang.reflect.Method;

/**
 * Captures what the device plays and sends it to the PC as raw PCM:
 * 48 kHz, stereo, 16-bit little-endian.
 *
 * Two ways, tried in this order:
 *  1. "Playback capture" with an audio policy (Android 13+). With the
 *     LOOP_BACK_RENDER route the device keeps playing the sound ("both");
 *     with LOOP_BACK it goes silent ("pc").
 *  2. The REMOTE_SUBMIX source (Android 11+), for "pc" only: the device goes
 *     silent while it is captured.
 * (The audio policy approach follows scrcpy, Apache License 2.0.)
 */
final class AudioCapture {

    static final int SAMPLE_RATE = 48000;
    static final int CHANNELS = 2;
    private static final int CHANNEL_MASK = AudioFormat.CHANNEL_IN_STEREO;
    private static final int ENCODING = AudioFormat.ENCODING_PCM_16BIT;
    // 10 ms of sound per packet: 48000 * 2 channels * 2 bytes / 100
    private static final int CHUNK = SAMPLE_RATE * CHANNELS * 2 / 100;

    private AudioCapture() {
    }

    static void serve(OutputStream out, boolean keepOnDevice) throws IOException {
        if (Build.VERSION.SDK_INT < 30) {
            Server.writeLine(out, "ERR sound needs Android 11 or later");
            return;
        }
        AudioRecord record = null;
        String method = null;
        String firstError = null;
        try {
            record = playbackCapture(keepOnDevice);
            method = keepOnDevice ? "playback-both" : "playback-pc";
        } catch (Throwable t) {
            firstError = Server.describe(t);
            System.out.println("INFO playback capture failed: " + firstError);
        }
        if (record == null && !keepOnDevice) {
            try {
                record = submixCapture();
                method = "submix";
            } catch (Throwable t) {
                System.out.println("INFO submix capture failed: " + Server.describe(t));
                if (firstError == null) {
                    firstError = Server.describe(t);
                }
            }
        }
        if (record == null) {
            Server.writeLine(out, "ERR " + (keepOnDevice
                    ? "sound on both is not possible on this device: " + firstError
                    : "sound capture failed: " + firstError));
            return;
        }
        try {
            record.startRecording();
            if (record.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                Server.writeLine(out, "ERR the device refused to start the capture");
                return;
            }
            Server.writeLine(out, "OK " + SAMPLE_RATE + " " + CHANNELS + " " + method);
            System.out.println("INFO audio started (" + method + ")");
            byte[] buffer = new byte[CHUNK];
            while (true) {
                int read = record.read(buffer, 0, buffer.length);
                if (read < 0) {
                    throw new IOException("AudioRecord.read() returned " + read);
                }
                if (read > 0) {
                    out.write(buffer, 0, read);
                }
            }
        } finally {
            try {
                record.stop();
            } catch (Throwable ignored) {
                // stopping anyway
            }
            record.release();
        }
    }

    private static AudioFormat format() {
        return new AudioFormat.Builder()
                .setEncoding(ENCODING)
                .setSampleRate(SAMPLE_RATE)
                .setChannelMask(CHANNEL_MASK)
                .build();
    }

    private static int bufferSize() {
        int min = AudioRecord.getMinBufferSize(SAMPLE_RATE, CHANNEL_MASK, ENCODING);
        return Math.max(min, CHUNK) * 4;
    }

    /** REMOTE_SUBMIX: all the device's sound, the device goes silent. */
    private static AudioRecord submixCapture() {
        AudioRecord.Builder builder = new AudioRecord.Builder();
        if (Build.VERSION.SDK_INT >= 31) {
            builder.setContext(FakeContext.get());
        }
        builder.setAudioSource(MediaRecorder.AudioSource.REMOTE_SUBMIX);
        builder.setAudioFormat(format());
        builder.setBufferSizeInBytes(bufferSize());
        AudioRecord record = builder.build();
        if (record.getState() != AudioRecord.STATE_INITIALIZED) {
            record.release();
            throw new IllegalStateException("AudioRecord not initialized");
        }
        return record;
    }

    /** Playback capture through an audio policy (hidden APIs, Android 13+). */
    private static AudioRecord playbackCapture(boolean keepOnDevice) throws Exception {
        if (Build.VERSION.SDK_INT < 33) {
            throw new UnsupportedOperationException("needs Android 13");
        }
        Class<?> ruleClass = Class.forName("android.media.audiopolicy.AudioMixingRule");
        Class<?> ruleBuilderClass = Class.forName("android.media.audiopolicy.AudioMixingRule$Builder");
        Object ruleBuilder = ruleBuilderClass.getConstructor().newInstance();

        // Capture what apps play (not microphones).
        int mixRolePlayers = ruleClass.getField("MIX_ROLE_PLAYERS").getInt(null);
        ruleBuilderClass.getMethod("setTargetMixRole", int.class).invoke(ruleBuilder, mixRolePlayers);

        // Media, games and unknown uses: what games and emulators play.
        int matchUsage = ruleClass.getField("RULE_MATCH_ATTRIBUTE_USAGE").getInt(null);
        Method addMixRule = ruleBuilderClass.getMethod("addMixRule", int.class, Object.class);
        int[] usages = {AudioAttributes.USAGE_MEDIA, AudioAttributes.USAGE_GAME,
                AudioAttributes.USAGE_UNKNOWN};
        for (int usage : usages) {
            AudioAttributes attributes = new AudioAttributes.Builder().setUsage(usage).build();
            addMixRule.invoke(ruleBuilder, matchUsage, attributes);
        }
        Object rule = ruleBuilderClass.getMethod("build").invoke(ruleBuilder);

        Class<?> mixClass = Class.forName("android.media.audiopolicy.AudioMix");
        Class<?> mixBuilderClass = Class.forName("android.media.audiopolicy.AudioMix$Builder");
        Object mixBuilder = mixBuilderClass.getConstructor(ruleClass).newInstance(rule);
        mixBuilderClass.getMethod("setFormat", AudioFormat.class).invoke(mixBuilder, format());
        String routeName = keepOnDevice ? "ROUTE_FLAG_LOOP_BACK_RENDER" : "ROUTE_FLAG_LOOP_BACK";
        int route = mixClass.getField(routeName).getInt(null);
        mixBuilderClass.getMethod("setRouteFlags", int.class).invoke(mixBuilder, route);
        Object mix = mixBuilderClass.getMethod("build").invoke(mixBuilder);

        Class<?> policyClass = Class.forName("android.media.audiopolicy.AudioPolicy");
        Class<?> policyBuilderClass = Class.forName("android.media.audiopolicy.AudioPolicy$Builder");
        Object policyBuilder = policyBuilderClass.getConstructor(android.content.Context.class)
                .newInstance(FakeContext.get());
        policyBuilderClass.getMethod("addMix", mixClass).invoke(policyBuilder, mix);
        Object policy = policyBuilderClass.getMethod("build").invoke(policyBuilder);

        Method register = AudioManager.class.getDeclaredMethod("registerAudioPolicyStatic", policyClass);
        register.setAccessible(true);
        int result = (Integer) register.invoke(null, policy);
        if (result != 0) {
            throw new IllegalStateException("registerAudioPolicy() returned " + result);
        }
        AudioRecord record = (AudioRecord) policyClass.getMethod("createAudioRecordSink", mixClass)
                .invoke(policy, mix);
        if (record == null || record.getState() != AudioRecord.STATE_INITIALIZED) {
            throw new IllegalStateException("no AudioRecord from the audio policy");
        }
        return record;
    }
}
