package com.spotilinux.mobile;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ServiceInfo;
import android.content.res.AssetFileDescriptor;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.media.AudioAttributes;
import android.media.AudioDeviceCallback;
import android.media.AudioDeviceInfo;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.MediaMetadata;
import android.media.MediaPlayer;
import android.media.audiofx.Equalizer;
import android.media.audiofx.Visualizer;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Base64;
import android.view.KeyEvent;

import java.io.File;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.HashMap;
import java.util.Map;

public class MediaPlaybackService extends Service implements AudioManager.OnAudioFocusChangeListener {
    public static final String CHANNEL_ID = "spotilinux_media_channel";
    public static final int NOTIFICATION_ID = 2026;

    public static final String ACTION_PLAY_SOURCE = "com.spotilinux.mobile.ACTION_PLAY_SOURCE";
    public static final String ACTION_PLAY_PAUSE = "com.spotilinux.mobile.ACTION_PLAY_PAUSE";
    public static final String ACTION_PLAY = "com.spotilinux.mobile.ACTION_PLAY";
    public static final String ACTION_PAUSE = "com.spotilinux.mobile.ACTION_PAUSE";
    public static final String ACTION_NEXT = "com.spotilinux.mobile.ACTION_NEXT";
    public static final String ACTION_PREV = "com.spotilinux.mobile.ACTION_PREV";
    public static final String ACTION_SEEK = "com.spotilinux.mobile.ACTION_SEEK";
    public static final String ACTION_SET_REPEAT = "com.spotilinux.mobile.ACTION_SET_REPEAT";
    public static final String ACTION_SET_EQ = "com.spotilinux.mobile.ACTION_SET_EQ";
    public static final String ACTION_STOP = "com.spotilinux.mobile.ACTION_STOP";

    private static MediaPlaybackService instance;

    private MediaPlayer mediaPlayer;
    private Equalizer audioEqualizer;
    private Visualizer audioVisualizer;
    private int visualizerSessionId = -1;
    private MediaSession mediaSession;
    private AudioManager audioManager;
    private AudioFocusRequest audioFocusRequest;
    private PowerManager.WakeLock wakeLock;
    private WifiManager.WifiLock wifiLock;
    private Handler uiSyncHandler;
    private long lastSpectrumDispatchMs = 0L;

    private String currentTitle = "SpotiLinux Mobile";
    private String currentArtist = "Maomao & Cloud Edition";
    private String currentAlbum = "SpotiLinux";
    private String currentSource = "";
    private String currentAuthToken = "";
    private String currentCoverUrl = "";
    private boolean isPlaying = false;
    private boolean isPrepared = false;
    private boolean repeatOne = false;
    private boolean resumeOnFocusGain = false;
    private float[] currentEqGains = new float[]{0f, 0f, 0f, 0f, 0f};
    private Bitmap currentCoverBitmap = null;
    private Bitmap defaultLauncherBitmap = null;

    private final Runnable progressRunnable = new Runnable() {
        @Override
        public void run() {
            if (mediaPlayer != null && isPrepared && isPlaying) {
                try {
                    long pos = mediaPlayer.getCurrentPosition();
                    long dur = mediaPlayer.getDuration();
                    if (dur <= 0) dur = 28000L;
                    MainActivity.notifyWebProgress(pos, dur, true);
                } catch (Exception ignored) {
                }
            }
            if (uiSyncHandler != null) {
                uiSyncHandler.postDelayed(this, 250);
            }
        }
    };

    public static MediaPlaybackService getInstance() {
        return instance;
    }

    private boolean noisyReceiverRegistered = false;
    private final BroadcastReceiver becomingNoisyReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (intent == null) return;
            String act = intent.getAction();
            if (AudioManager.ACTION_AUDIO_BECOMING_NOISY.equals(act)) {
                handleHardwareAudioRouteLost("Audífonos / Bluetooth desconectados");
            } else if (Intent.ACTION_HEADSET_PLUG.equals(act)) {
                int state = intent.getIntExtra("state", -1);
                if (state == 0) {
                    handleHardwareAudioRouteLost("Cable auxiliar / audífonos desconectados");
                }
            }
        }
    };
    private AudioDeviceCallback audioDeviceCallback = null;

    private void handleHardwareAudioRouteLost(String reason) {
        if (isPlaying) {
            pauseNativePlayback();
        }
        MainActivity.dispatchJs("if(window.onHardwareAudioRouteLost){window.onHardwareAudioRouteLost();}");
    }

    private void registerAudioRouteMonitors() {
        try {
            IntentFilter filter = new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY);
            filter.addAction(Intent.ACTION_HEADSET_PLUG);
            if (Build.VERSION.SDK_INT >= 33) {
                registerReceiver(becomingNoisyReceiver, filter, Context.RECEIVER_NOT_EXPORTED);
            } else {
                registerReceiver(becomingNoisyReceiver, filter);
            }
            noisyReceiverRegistered = true;
        } catch (Throwable ignored) {}

        if (audioManager != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            try {
                audioDeviceCallback = new AudioDeviceCallback() {
                    @Override
                    public void onAudioDevicesRemoved(AudioDeviceInfo[] removedDevices) {
                        if (removedDevices == null || !isPlaying) return;
                        for (AudioDeviceInfo dev : removedDevices) {
                            if (dev == null || !dev.isSink()) continue;
                            int t = dev.getType();
                            if (t == AudioDeviceInfo.TYPE_WIRED_HEADPHONES
                                    || t == AudioDeviceInfo.TYPE_WIRED_HEADSET
                                    || t == AudioDeviceInfo.TYPE_LINE_ANALOG
                                    || t == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP
                                    || t == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                                    || t == AudioDeviceInfo.TYPE_USB_HEADSET
                                    || t == AudioDeviceInfo.TYPE_USB_DEVICE
                                    || t == 26 /* TYPE_BLE_HEADSET */) {
                                handleHardwareAudioRouteLost("Salida externa desconectada");
                                break;
                            }
                        }
                    }
                };
                audioManager.registerAudioDeviceCallback(audioDeviceCallback, uiSyncHandler);
            } catch (Throwable ignored) {}
        }
    }

    private void unregisterAudioRouteMonitors() {
        if (noisyReceiverRegistered) {
            try {
                unregisterReceiver(becomingNoisyReceiver);
            } catch (Throwable ignored) {}
            noisyReceiverRegistered = false;
        }
        if (audioManager != null && audioDeviceCallback != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            try {
                audioManager.unregisterAudioDeviceCallback(audioDeviceCallback);
            } catch (Throwable ignored) {}
            audioDeviceCallback = null;
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
        try {
            defaultLauncherBitmap = BitmapFactory.decodeResource(getResources(), R.drawable.ic_launcher);
        } catch (Throwable ignored) {}
        createNotificationChannel();

        audioManager = (AudioManager) getSystemService(Context.AUDIO_SERVICE);

        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        if (pm != null) {
            wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "SpotiLinux::MediaWakeLock");
            wakeLock.setReferenceCounted(false);
        }

        WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        if (wm != null) {
            wifiLock = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "SpotiLinux::WifiLock");
            wifiLock.setReferenceCounted(false);
        }

        uiSyncHandler = new Handler(Looper.getMainLooper());
        uiSyncHandler.post(progressRunnable);

        initMediaPlayer();
        initMediaSession();
        registerAudioRouteMonitors();

        // Iniciar en primer plano inmediatamente para satisfacer el contrato de Android (elimina ANR / RemoteServiceException)
        startForegroundImmediately();
    }

    private void startForegroundImmediately() {
        try {
            Notification notification = buildMediaNotification();
            if (Build.VERSION.SDK_INT >= 34) {
                try {
                    startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
                } catch (Throwable t) {
                    startForeground(NOTIFICATION_ID, notification);
                }
            } else {
                startForeground(NOTIFICATION_ID, notification);
            }
        } catch (Throwable ignored) {
        }
    }

    private void initMediaPlayer() {
        releaseVisualizer();
        if (mediaPlayer != null) {
            try {
                mediaPlayer.release();
            } catch (Exception ignored) {
            }
        }
        mediaPlayer = new MediaPlayer();
        mediaPlayer.setAudioAttributes(
                new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                        .build()
        );
        mediaPlayer.setWakeMode(getApplicationContext(), PowerManager.PARTIAL_WAKE_LOCK);

        mediaPlayer.setOnPreparedListener(new MediaPlayer.OnPreparedListener() {
            @Override
            public void onPrepared(MediaPlayer mp) {
                isPrepared = true;
                mp.setLooping(repeatOne);
                setupHardwareEqualizer(mp.getAudioSessionId());
                setupVisualizer(mp.getAudioSessionId());
                if (requestAudioFocus()) {
                    acquireLocks();
                    mp.start();
                    isPlaying = true;
                    syncEverything();
                }
            }
        });

        mediaPlayer.setOnCompletionListener(new MediaPlayer.OnCompletionListener() {
            @Override
            public void onCompletion(MediaPlayer mp) {
                if (repeatOne) {
                    mp.seekTo(0);
                    mp.start();
                    isPlaying = true;
                    syncEverything();
                } else {
                    MainActivity.dispatchMediaCommandToWeb("ended_next");
                }
            }
        });

        mediaPlayer.setOnErrorListener(new MediaPlayer.OnErrorListener() {
            @Override
            public boolean onError(MediaPlayer mp, int what, int extra) {
                isPrepared = false;
                isPlaying = false;
                syncEverything();
                MainActivity.dispatchMediaCommandToWeb("playback_error");
                return true;
            }
        });
    }

    /**
     * Analiza el espectro REAL de la reproducción (FFT del propio MediaPlayer) y lo envía al WebView
     * como 28 bandas logarítmicas. Maomao y las ondas se sincronizan con esta señal.
     * Requiere el permiso RECORD_AUDIO (Android lo exige para Visualizer; no se captura el micrófono).
     */
    private void setupVisualizer(int audioSessionId) {
        visualizerSessionId = audioSessionId;
        releaseVisualizer();
        try {
            audioVisualizer = new Visualizer(audioSessionId);
            int[] range = Visualizer.getCaptureSizeRange();
            final int captureSize = Math.min(1024, range[1]);
            audioVisualizer.setCaptureSize(captureSize);
            int rate = Math.min(Visualizer.getMaxCaptureRate(), 24000); // hasta 24 Hz
            audioVisualizer.setDataCaptureListener(new Visualizer.OnDataCaptureListener() {
                @Override
                public void onWaveFormDataCapture(Visualizer v, byte[] waveform, int samplingRate) {
                }

                @Override
                public void onFftDataCapture(Visualizer v, byte[] fft, int samplingRateMilliHz) {
                    if (!MainActivity.uiVisible || !isPlaying) return;
                    final int bars = 28;
                    float sr = samplingRateMilliHz / 1000f;
                    if (sr <= 0) sr = 44100f;
                    float binHz = sr / captureSize;
                    int maxBin = fft.length / 2 - 1;
                    double fMin = 45.0, fMax = Math.min(9000.0, sr * 0.45);
                    StringBuilder sb = new StringBuilder("[");
                    int maxPeak = 0;
                    for (int b = 0; b < bars; b++) {
                        double lo = fMin * Math.pow(fMax / fMin, b / (double) bars);
                        double hi = fMin * Math.pow(fMax / fMin, (b + 1) / (double) bars);
                        int ia = Math.max(1, (int) Math.floor(lo / binHz));
                        int ib = Math.min(maxBin, Math.max(ia, (int) Math.ceil(hi / binHz)));
                        double peak = 0.0;
                        for (int k = ia; k <= ib; k++) {
                            double re = fft[2 * k];
                            double im = fft[2 * k + 1];
                            double m = Math.sqrt(re * re + im * im);
                            if (m > peak) peak = m;
                        }
                        int pInt = (int) Math.round(peak);
                        if (pInt > maxPeak) maxPeak = pInt;
                        if (b > 0) sb.append(',');
                        sb.append(pInt);
                    }
                    sb.append(']');
                    long now = System.currentTimeMillis();
                    if (maxPeak > 2 && (now - lastSpectrumDispatchMs >= 60)) {
                        lastSpectrumDispatchMs = now;
                        MainActivity.dispatchJs("if(window.onNativeSpectrum){window.onNativeSpectrum(" + sb + ");}");
                    }
                }
            }, rate, false, true);
            audioVisualizer.setEnabled(true);
        } catch (Exception e) {
            // Sin permiso RECORD_AUDIO o dispositivo sin soporte: la interfaz usa un ritmo suave de respaldo
            audioVisualizer = null;
        }
    }

    private void releaseVisualizer() {
        if (audioVisualizer != null) {
            try {
                audioVisualizer.setEnabled(false);
                audioVisualizer.release();
            } catch (Exception ignored) {
            }
            audioVisualizer = null;
        }
    }

    /** Se llama cuando el usuario concede RECORD_AUDIO después de que ya empezó la reproducción. */
    public void retryVisualizer() {
        if (audioVisualizer == null && visualizerSessionId >= 0 && mediaPlayer != null && isPrepared) {
            setupVisualizer(visualizerSessionId);
        }
    }

    private void setupHardwareEqualizer(int audioSessionId) {
        try {
            if (audioEqualizer != null) {
                audioEqualizer.release();
            }
            audioEqualizer = new Equalizer(0, audioSessionId);
            audioEqualizer.setEnabled(true);
            applyEqGainsToHardware();
        } catch (Exception ignored) {
        }
    }

    private void applyEqGainsToHardware() {
        if (audioEqualizer == null) return;
        try {
            short bands = audioEqualizer.getNumberOfBands();
            short[] range = audioEqualizer.getBandLevelRange();
            short minLevel = range[0]; // ej. -1500 mB (-15 dB)
            short maxLevel = range[1]; // ej. +1500 mB (+15 dB)
            for (short b = 0; b < bands && b < currentEqGains.length; b++) {
                int mB = Math.round(currentEqGains[b] * 100f);
                short clamped = (short) Math.max(minLevel, Math.min(maxLevel, mB));
                audioEqualizer.setBandLevel(b, clamped);
            }
        } catch (Exception ignored) {
        }
    }

    private void initMediaSession() {
        mediaSession = new MediaSession(this, "SpotiLinuxMediaSession");
        mediaSession.setFlags(
                MediaSession.FLAG_HANDLES_MEDIA_BUTTONS | MediaSession.FLAG_HANDLES_TRANSPORT_CONTROLS
        );

        Intent mediaButtonIntent = new Intent(Intent.ACTION_MEDIA_BUTTON);
        mediaButtonIntent.setClass(this, MediaPlaybackService.class);
        int piFlags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        PendingIntent mbrIntent = PendingIntent.getService(this, 99, mediaButtonIntent, piFlags);
        mediaSession.setMediaButtonReceiver(mbrIntent);

        mediaSession.setCallback(new MediaSession.Callback() {
            @Override
            public boolean onMediaButtonEvent(Intent mediaButtonIntent) {
                KeyEvent ke = mediaButtonIntent.getParcelableExtra(Intent.EXTRA_KEY_EVENT);
                if (ke != null && ke.getAction() == KeyEvent.ACTION_DOWN) {
                    int code = ke.getKeyCode();
                    if (code == KeyEvent.KEYCODE_MEDIA_PLAY) {
                        resumeNativePlayback();
                        return true;
                    } else if (code == KeyEvent.KEYCODE_MEDIA_PAUSE) {
                        pauseNativePlayback();
                        return true;
                    } else if (code == KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE || code == KeyEvent.KEYCODE_HEADSETHOOK) {
                        toggleNativePlayback();
                        return true;
                    } else if (code == KeyEvent.KEYCODE_MEDIA_NEXT) {
                        MainActivity.dispatchMediaCommandToWeb("next");
                        return true;
                    } else if (code == KeyEvent.KEYCODE_MEDIA_PREVIOUS) {
                        MainActivity.dispatchMediaCommandToWeb("prev");
                        return true;
                    }
                }
                return super.onMediaButtonEvent(mediaButtonIntent);
            }

            @Override
            public void onPlay() {
                resumeNativePlayback();
            }

            @Override
            public void onPause() {
                pauseNativePlayback();
            }

            @Override
            public void onSkipToNext() {
                MainActivity.dispatchMediaCommandToWeb("next");
            }

            @Override
            public void onSkipToPrevious() {
                MainActivity.dispatchMediaCommandToWeb("prev");
            }

            @Override
            public void onSeekTo(long pos) {
                seekNativePlayback((int) pos);
            }

            @Override
            public void onStop() {
                pauseNativePlayback();
            }
        });
        mediaSession.setActive(true);
    }

    private boolean requestAudioFocus() {
        if (audioManager == null) return true;
        int res;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            if (audioFocusRequest == null) {
                AudioAttributes attrs = new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                        .build();
                audioFocusRequest = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                        .setAudioAttributes(attrs)
                        .setAcceptsDelayedFocusGain(true)
                        .setOnAudioFocusChangeListener(this)
                        .build();
            }
            res = audioManager.requestAudioFocus(audioFocusRequest);
        } else {
            res = audioManager.requestAudioFocus(this, AudioManager.STREAM_MUSIC, AudioManager.AUDIOFOCUS_GAIN);
        }
        return res == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
    }

    @Override
    public void onAudioFocusChange(int focusChange) {
        if (focusChange == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT || focusChange == AudioManager.AUDIOFOCUS_LOSS) {
            // Pausa temporal o interrupción de otra app (Instagram, TikTok, WhatsApp, llamada, etc.)
            if (isPlaying || (mediaPlayer != null && isPrepared && mediaPlayer.isPlaying())) {
                resumeOnFocusGain = true;
                if (mediaPlayer != null && isPrepared) {
                    try {
                        if (mediaPlayer.isPlaying()) mediaPlayer.pause();
                    } catch (Exception ignored) {
                    }
                }
                isPlaying = false;
                syncEverything();
            }
        } else if (focusChange == AudioManager.AUDIOFOCUS_GAIN) {
            if (resumeOnFocusGain) {
                resumeOnFocusGain = false;
                resumeNativePlayback();
            } else if (mediaPlayer != null && isPrepared) {
                try {
                    mediaPlayer.setVolume(1.0f, 1.0f);
                } catch (Exception ignored) {
                }
            }
        } else if (focusChange == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK) {
            // Cuando otra app emite audio breve (ej. nota de voz de WhatsApp o reel), pausamos y marcamos para reanudar al finalizar
            if (isPlaying || (mediaPlayer != null && isPrepared && mediaPlayer.isPlaying())) {
                resumeOnFocusGain = true;
                if (mediaPlayer != null && isPrepared) {
                    try {
                        if (mediaPlayer.isPlaying()) mediaPlayer.pause();
                    } catch (Exception ignored) {
                    }
                }
                isPlaying = false;
                syncEverything();
            }
        }
    }

    private final Runnable delayedReleaseLocksRunnable = new Runnable() {
        @Override
        public void run() {
            if (!isPlaying) {
                releaseLocks();
            }
        }
    };

    private void acquireLocks() {
        try {
            if (uiSyncHandler != null) {
                uiSyncHandler.removeCallbacks(delayedReleaseLocksRunnable);
            }
            if (wakeLock != null && !wakeLock.isHeld()) {
                wakeLock.acquire(6 * 60 * 60 * 1000L);
            }
            if (wifiLock != null && !wifiLock.isHeld()) {
                wifiLock.acquire();
            }
        } catch (Exception ignored) {
        }
    }

    private void releaseLocks() {
        try {
            if (wakeLock != null && wakeLock.isHeld()) {
                wakeLock.release();
            }
            if (wifiLock != null && wifiLock.isHeld()) {
                wifiLock.release();
            }
        } catch (Exception ignored) {
        }
    }

    private void updateCoverBitmap(final String coverUrl) {
        if (coverUrl == null || coverUrl.isEmpty()) {
            currentCoverBitmap = null;
            return;
        }
        new Thread(new Runnable() {
            @Override
            public void run() {
                Bitmap bmp = null;
                try {
                    if (coverUrl.startsWith("data:image/")) {
                        int comma = coverUrl.indexOf(',');
                        if (comma > 0) {
                            String b64 = coverUrl.substring(comma + 1);
                            byte[] bytes = Base64.decode(b64, Base64.DEFAULT);
                            bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.length);
                        }
                    } else if (coverUrl.startsWith("http://") || coverUrl.startsWith("https://")) {
                        HttpURLConnection conn = (HttpURLConnection) new URL(coverUrl).openConnection();
                        conn.setConnectTimeout(6000);
                        conn.setReadTimeout(8000);
                        try (InputStream in = conn.getInputStream()) {
                            bmp = BitmapFactory.decodeStream(in);
                        }
                    } else if (coverUrl.startsWith("content://")) {
                        try (InputStream in = getContentResolver().openInputStream(Uri.parse(coverUrl))) {
                            bmp = BitmapFactory.decodeStream(in);
                        }
                    } else if (coverUrl.startsWith("file://")) {
                        bmp = BitmapFactory.decodeFile(Uri.parse(coverUrl).getPath());
                    } else if (coverUrl.startsWith("tracks/")) {
                        try (InputStream in = getAssets().open("www/" + coverUrl)) {
                            bmp = BitmapFactory.decodeStream(in);
                        }
                    } else {
                        File f = new File(coverUrl);
                        if (f.exists()) {
                            bmp = BitmapFactory.decodeFile(f.getAbsolutePath());
                        }
                    }
                } catch (Throwable ignored) {
                }

                if (bmp != null) {
                    int maxDim = 512;
                    if (bmp.getWidth() > maxDim || bmp.getHeight() > maxDim) {
                        float ratio = Math.min((float) maxDim / bmp.getWidth(), (float) maxDim / bmp.getHeight());
                        int w = Math.max(1, Math.round(bmp.getWidth() * ratio));
                        int h = Math.max(1, Math.round(bmp.getHeight() * ratio));
                        bmp = Bitmap.createScaledBitmap(bmp, w, h, true);
                    }
                    currentCoverBitmap = bmp;
                    if (uiSyncHandler != null) {
                        uiSyncHandler.post(new Runnable() {
                            @Override
                            public void run() {
                                syncEverything();
                            }
                        });
                    }
                }
            }
        }).start();
    }

    public void loadAndPlaySource(String src, String title, String artist, String album, String authToken) {
        loadAndPlaySource(src, title, artist, album, authToken, "");
    }

    public void loadAndPlaySource(String src, String title, String artist, String album, String authToken, String coverUrl) {
        String normalizedSrc = src != null ? src : "";
        if (normalizedSrc.startsWith("https://drive.google.com/uc?export=download&id=")) {
            String fid = normalizedSrc.substring("https://drive.google.com/uc?export=download&id=".length());
            int amp = fid.indexOf('&');
            if (amp > 0) fid = fid.substring(0, amp);
            normalizedSrc = "https://drive.usercontent.google.com/download?id=" + fid + "&export=download&confirm=t";
        }
        this.currentSource = normalizedSrc;
        this.currentTitle = title != null ? title : "MaoMusic";
        this.currentArtist = artist != null ? artist : "MaoMusic Mobile";
        this.currentAlbum = album != null ? album : "MaoMusic";
        this.currentAuthToken = authToken != null ? authToken : "";
        this.currentCoverUrl = coverUrl != null ? coverUrl : "";
        updateCoverBitmap(this.currentCoverUrl);

        acquireLocks();
        if (mediaPlayer == null) {
            initMediaPlayer();
        }

        try {
            isPrepared = false;
            mediaPlayer.reset();
            mediaPlayer.setAudioAttributes(
                    new AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_MEDIA)
                            .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                            .build()
            );

            if (currentSource.startsWith("tracks/")) {
                // Pista integrada en assets/www/tracks/...
                AssetFileDescriptor afd = getAssets().openFd("www/" + currentSource);
                mediaPlayer.setDataSource(afd.getFileDescriptor(), afd.getStartOffset(), afd.getLength());
                afd.close();
            } else if (currentSource.startsWith("http://") || currentSource.startsWith("https://")) {
                // Streaming en línea (ej. Google Drive con o sin Bearer Token)
                Map<String, String> headers = new HashMap<>();
                if (!currentAuthToken.isEmpty()) {
                    headers.put("Authorization", "Bearer " + currentAuthToken);
                }
                mediaPlayer.setDataSource(getApplicationContext(), Uri.parse(currentSource), headers);
            } else if (currentSource.startsWith("content://") || currentSource.startsWith("file://")) {
                mediaPlayer.setDataSource(getApplicationContext(), Uri.parse(currentSource));
            } else {
                // Ruta directa de archivo en la carpeta de la aplicación
                mediaPlayer.setDataSource(currentSource);
            }

            mediaPlayer.prepareAsync();
            isPlaying = true;
            syncEverything();
        } catch (Exception e) {
            isPlaying = false;
            syncEverything();
            MainActivity.dispatchMediaCommandToWeb("playback_error");
        }
    }

    public void toggleNativePlayback() {
        if (isPlaying) {
            pauseNativePlayback();
        } else {
            resumeNativePlayback();
        }
    }

    public void resumeNativePlayback() {
        resumeOnFocusGain = false;
        acquireLocks();
        requestAudioFocus();
        if (mediaPlayer != null && isPrepared) {
            try {
                mediaPlayer.setVolume(1.0f, 1.0f);
                mediaPlayer.start();
                isPlaying = true;
                syncEverything();
                return;
            } catch (Exception ignored) {
            }
        }
        // Si aún no había pista preparada, recargar la actual o pedir a la UI que inicie la pista 0
        if (!currentSource.isEmpty()) {
            loadAndPlaySource(currentSource, currentTitle, currentArtist, currentAlbum, currentAuthToken, currentCoverUrl);
        } else {
            MainActivity.dispatchMediaCommandToWeb("play");
        }
    }

    public void pauseNativePlayback() {
        resumeOnFocusGain = false;
        if (mediaPlayer != null && isPrepared) {
            try {
                if (mediaPlayer.isPlaying()) {
                    mediaPlayer.pause();
                }
            } catch (Exception ignored) {
            }
        }
        isPlaying = false;
        // Liberamos el WakeLock de forma diferida (60s) para que los audífonos Bluetooth
        // puedan reanudar la reproducción rápida, pero sin drenar batería si queda en pausa.
        if (uiSyncHandler != null) {
            uiSyncHandler.removeCallbacks(delayedReleaseLocksRunnable);
            uiSyncHandler.postDelayed(delayedReleaseLocksRunnable, 60_000L);
        }
        syncEverything();
    }

    public void seekNativePlayback(int posMs) {
        if (mediaPlayer != null && isPrepared) {
            try {
                mediaPlayer.seekTo(Math.max(0, posMs));
                syncEverything();
            } catch (Exception ignored) {
            }
        }
    }

    public void setRepeatMode(String mode) {
        if (mode == null) mode = "off";
        this.repeatOne = "one".equalsIgnoreCase(mode);
        if (mediaPlayer != null && isPrepared) {
            try {
                mediaPlayer.setLooping(this.repeatOne);
            } catch (Exception ignored) {
            }
        }
    }

    public void setRepeatMode(boolean loop) {
        setRepeatMode(loop ? "all" : "off");
    }

    public void setEqBandGain(int bandIndex, float gainDb) {
        if (bandIndex >= 0 && bandIndex < currentEqGains.length) {
            currentEqGains[bandIndex] = gainDb;
            applyEqGainsToHardware();
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        startForegroundImmediately();
        if (intent != null && intent.getAction() != null) {
            String action = intent.getAction();
            if (Intent.ACTION_MEDIA_BUTTON.equals(action)) {
                KeyEvent ke = intent.getParcelableExtra(Intent.EXTRA_KEY_EVENT);
                if (ke != null && ke.getAction() == KeyEvent.ACTION_DOWN) {
                    int code = ke.getKeyCode();
                    if (code == KeyEvent.KEYCODE_MEDIA_PLAY) resumeNativePlayback();
                    else if (code == KeyEvent.KEYCODE_MEDIA_PAUSE) pauseNativePlayback();
                    else if (code == KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE || code == KeyEvent.KEYCODE_HEADSETHOOK) toggleNativePlayback();
                    else if (code == KeyEvent.KEYCODE_MEDIA_NEXT) MainActivity.dispatchMediaCommandToWeb("next");
                    else if (code == KeyEvent.KEYCODE_MEDIA_PREVIOUS) MainActivity.dispatchMediaCommandToWeb("prev");
                }
                return START_STICKY;
            } else if (ACTION_PLAY_SOURCE.equals(action)) {
                loadAndPlaySource(
                        intent.getStringExtra("src"),
                        intent.getStringExtra("title"),
                        intent.getStringExtra("artist"),
                        intent.getStringExtra("album"),
                        intent.getStringExtra("authToken"),
                        intent.getStringExtra("coverUrl")
                );
                return START_STICKY;
            } else if (ACTION_PLAY_PAUSE.equals(action)) {
                toggleNativePlayback();
                return START_STICKY;
            } else if (ACTION_PLAY.equals(action)) {
                resumeNativePlayback();
                return START_STICKY;
            } else if (ACTION_PAUSE.equals(action)) {
                pauseNativePlayback();
                return START_STICKY;
            } else if (ACTION_NEXT.equals(action)) {
                MainActivity.dispatchMediaCommandToWeb("next");
                return START_STICKY;
            } else if (ACTION_PREV.equals(action)) {
                if (mediaPlayer != null && isPrepared && mediaPlayer.getCurrentPosition() > 3200) {
                    seekNativePlayback(0);
                } else {
                    MainActivity.dispatchMediaCommandToWeb("prev");
                }
                return START_STICKY;
            } else if (ACTION_SEEK.equals(action)) {
                seekNativePlayback(intent.getIntExtra("posMs", 0));
                return START_STICKY;
            } else if (ACTION_SET_REPEAT.equals(action)) {
                if (intent.hasExtra("repeat_mode")) {
                    setRepeatMode(intent.getStringExtra("repeat_mode"));
                } else {
                    setRepeatMode(intent.getBooleanExtra("repeat", false));
                }
                return START_STICKY;
            } else if (ACTION_SET_EQ.equals(action)) {
                int idx = intent.getIntExtra("band", 0);
                float gain = intent.getFloatExtra("gain", 0f);
                setEqBandGain(idx, gain);
                return START_STICKY;
            } else if (ACTION_STOP.equals(action)) {
                pauseNativePlayback();
                stopForeground(true);
                stopSelf();
                return START_NOT_STICKY;
            }
        }

        syncEverything();
        return START_STICKY;
    }

    private void syncEverything() {
        long pos = 0L;
        long dur = 28000L;
        if (mediaPlayer != null && isPrepared) {
            try {
                pos = mediaPlayer.getCurrentPosition();
                dur = mediaPlayer.getDuration();
                if (dur <= 0) dur = 28000L;
            } catch (Exception ignored) {
            }
        }

        updateMediaSessionState(pos, dur);
        Notification notification = buildMediaNotification();

        try {
            if (Build.VERSION.SDK_INT >= 34) {
                try {
                    startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
                } catch (Throwable t) {
                    startForeground(NOTIFICATION_ID, notification);
                }
            } else {
                startForeground(NOTIFICATION_ID, notification);
            }
        } catch (Throwable e) {
            try {
                NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
                if (nm != null) {
                    nm.notify(NOTIFICATION_ID, notification);
                }
            } catch (Throwable ignored) {
            }
        }

        MainActivity.notifyWebProgress(pos, dur, isPlaying);
    }

    private void updateMediaSessionState(long posMs, long durMs) {
        if (mediaSession == null) return;
        Bitmap art = currentCoverBitmap != null ? currentCoverBitmap : defaultLauncherBitmap;

        MediaMetadata.Builder metaBuilder = new MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_TITLE, currentTitle)
                .putString(MediaMetadata.METADATA_KEY_ARTIST, currentArtist)
                .putString(MediaMetadata.METADATA_KEY_ALBUM, currentAlbum)
                .putLong(MediaMetadata.METADATA_KEY_DURATION, durMs);

        if (art != null) {
            metaBuilder.putBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART, art);
            metaBuilder.putBitmap(MediaMetadata.METADATA_KEY_ART, art);
            metaBuilder.putBitmap(MediaMetadata.METADATA_KEY_DISPLAY_ICON, art);
        }
        mediaSession.setMetadata(metaBuilder.build());

        int state = isPlaying ? PlaybackState.STATE_PLAYING : PlaybackState.STATE_PAUSED;
        float speed = isPlaying ? 1.0f : 0.0f;
        long actions = PlaybackState.ACTION_PLAY
                | PlaybackState.ACTION_PAUSE
                | PlaybackState.ACTION_PLAY_PAUSE
                | PlaybackState.ACTION_SKIP_TO_NEXT
                | PlaybackState.ACTION_SKIP_TO_PREVIOUS
                | PlaybackState.ACTION_SEEK_TO
                | PlaybackState.ACTION_STOP;

        PlaybackState playbackState = new PlaybackState.Builder()
                .setActions(actions)
                .setState(state, posMs, speed)
                .build();
        mediaSession.setPlaybackState(playbackState);
    }

    private Notification buildMediaNotification() {
        Intent openIntent = new Intent(this, MainActivity.class);
        openIntent.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        int piFlags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        PendingIntent contentPendingIntent = PendingIntent.getActivity(this, 0, openIntent, piFlags);

        PendingIntent prevPending = PendingIntent.getService(
                this, 1, new Intent(this, MediaPlaybackService.class).setAction(ACTION_PREV), piFlags);
        PendingIntent playPausePending = PendingIntent.getService(
                this, 2, new Intent(this, MediaPlaybackService.class).setAction(ACTION_PLAY_PAUSE), piFlags);
        PendingIntent nextPending = PendingIntent.getService(
                this, 3, new Intent(this, MediaPlaybackService.class).setAction(ACTION_NEXT), piFlags);

        int playPauseIcon = isPlaying ? android.R.drawable.ic_media_pause : android.R.drawable.ic_media_play;
        String playPauseLabel = isPlaying ? "Pausar" : "Reproducir";

        Notification.Action prevAction = new Notification.Action.Builder(
                android.R.drawable.ic_media_previous, "Anterior", prevPending).build();
        Notification.Action playPauseAction = new Notification.Action.Builder(
                playPauseIcon, playPauseLabel, playPausePending).build();
        Notification.Action nextAction = new Notification.Action.Builder(
                android.R.drawable.ic_media_next, "Siguiente", nextPending).build();

        Bitmap largeIcon = currentCoverBitmap != null ? currentCoverBitmap : defaultLauncherBitmap;

        Notification.Builder builder;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            builder = new Notification.Builder(this, CHANNEL_ID);
        } else {
            builder = new Notification.Builder(this);
        }

        Notification.MediaStyle mediaStyle = new Notification.MediaStyle()
                .setMediaSession(mediaSession.getSessionToken())
                .setShowActionsInCompactView(0, 1, 2);

        builder.setContentTitle(currentTitle)
                .setContentText(currentArtist)
                .setSubText(currentAlbum)
                .setSmallIcon(isPlaying ? android.R.drawable.ic_media_play : android.R.drawable.ic_media_pause)
                .setLargeIcon(largeIcon)
                .setContentIntent(contentPendingIntent)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setOngoing(isPlaying)
                .setOnlyAlertOnce(true)
                .setStyle(mediaStyle)
                .addAction(prevAction)
                .addAction(playPauseAction)
                .addAction(nextAction);

        return builder.build();
    }

    private void createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel channel = new NotificationChannel(
                    CHANNEL_ID,
                    "Reproducción de Música SpotiLinux",
                    NotificationManager.IMPORTANCE_LOW
            );
            channel.setDescription("Controles de reproducción en segundo plano, audífonos y bloqueo");
            channel.setShowBadge(false);
            channel.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) {
                nm.createNotificationChannel(channel);
            }
        }
    }

    @Override
    public void onDestroy() {
        instance = null;
        unregisterAudioRouteMonitors();
        if (uiSyncHandler != null) {
            uiSyncHandler.removeCallbacksAndMessages(null);
        }
        releaseVisualizer();
        if (audioEqualizer != null) {
            try {
                audioEqualizer.release();
            } catch (Exception ignored) {
            }
        }
        if (mediaPlayer != null) {
            try {
                mediaPlayer.release();
            } catch (Exception ignored) {
            }
        }
        if (wakeLock != null && wakeLock.isHeld()) {
            wakeLock.release();
        }
        if (wifiLock != null && wifiLock.isHeld()) {
            wifiLock.release();
        }
        if (mediaSession != null) {
            mediaSession.setActive(false);
            mediaSession.release();
        }
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
