package ru.medreport.app;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

/**
 * Обёртка веб-интерфейса MedReport. Приложение подключается к серверу
 * web_app.py, запущенному на компьютере (run_mobile.bat), и показывает
 * интерфейс во встроенном браузере.
 */
public class MainActivity extends Activity {

    private static final String PREFS = "medreport";
    private static final String KEY_URL = "server_url";
    private static final int FILE_CHOOSER_REQUEST = 1;

    private LinearLayout connectPanel;
    private EditText urlInput;
    private TextView connectStatus;
    private WebView webView;
    private ValueCallback<Uri[]> fileUploadCallback;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.WHITE);
        setContentView(root, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        // --- Экран подключения ---
        connectPanel = new LinearLayout(this);
        connectPanel.setOrientation(LinearLayout.VERTICAL);
        connectPanel.setPadding(dp(24), dp(48), dp(24), dp(24));

        TextView title = new TextView(this);
        title.setText("MedReport");
        title.setTextSize(30);
        title.setTextColor(Color.rgb(15, 90, 80));
        title.setPadding(0, 0, 0, dp(8));
        connectPanel.addView(title, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        TextView hint = new TextView(this);
        hint.setText("Запустите run_mobile.bat на компьютере и введите его адрес в сети "
                + "(команда ipconfig, строка «IPv4-адрес»), затем порт 8000:");
        hint.setTextSize(14);
        hint.setTextColor(Color.DKGRAY);
        hint.setPadding(0, 0, 0, dp(16));
        connectPanel.addView(hint, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        urlInput = new EditText(this);
        urlInput.setHint("http://192.168.1.20:8000");
        urlInput.setSingleLine(true);
        urlInput.setTextSize(16);
        urlInput.setInputType(android.text.InputType.TYPE_TEXT_VARIATION_URI);
        connectPanel.addView(urlInput, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        Button connect = new Button(this);
        connect.setText("Подключиться");
        connect.setOnClickListener(v -> tryConnect());
        LinearLayout.LayoutParams connectParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        connectParams.topMargin = dp(16);
        connectPanel.addView(connect, connectParams);

        Button restartServerHint = new Button(this);
        restartServerHint.setText("Открыть страницу подключения заново");
        restartServerHint.setOnClickListener(v -> showConnectScreen());
        connectPanel.addView(restartServerHint, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        connectStatus = new TextView(this);
        connectStatus.setText("");
        connectStatus.setTextColor(Color.rgb(170, 40, 40));
        connectStatus.setTextSize(13);
        connectPanel.addView(connectStatus, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        root.addView(connectPanel, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        // --- WebView с интерфейсом ---
        webView = new WebView(this);
        webView.setVisibility(View.GONE);
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        // Не кэшировать: интерфейс обновляется вместе с сервером на ПК.
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                // Все ссылки загружаем внутри WebView: интерфейс одностраничный.
                return false;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request,
                                        android.webkit.WebResourceError error) {
                if (!request.isForMainFrame()) {
                    return;
                }
                runOnUiThread(() -> {
                    connectStatus.setText("Не удалось подключиться. Проверьте, что на компьютере "
                            + "запущен run_mobile.bat, что телефон и компьютер в одной Wi-Fi сети, "
                            + "и что адрес введён верно (порт 8000).");
                    showConnectScreen();
                });
            }
        });
        webView.setDownloadListener((url, userAgent, contentDisposition, mimeType, contentLength) -> {
            try {
                DownloadManager.Request request = new DownloadManager.Request(Uri.parse(url));
                String cookie = CookieManager.getInstance().getCookie(url);
                if (cookie != null && !cookie.isEmpty()) {
                    request.addRequestHeader("Cookie", cookie);
                }
                request.addRequestHeader("User-Agent", userAgent);
                if (mimeType != null && !mimeType.isEmpty()) {
                    request.setMimeType(mimeType);
                }
                request.setTitle(downloadName(url, contentDisposition, mimeType));
                request.setNotificationVisibility(
                        DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                request.setDestinationInExternalPublicDir(
                        Environment.DIRECTORY_DOWNLOADS, downloadName(url, contentDisposition, mimeType));
                DownloadManager manager = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
                manager.enqueue(request);
                Toast.makeText(this, "Скачивание началось: папка «Загрузки»",
                        Toast.LENGTH_LONG).show();
            } catch (Exception e) {
                // Запасной путь: системный браузер умеет скачивать сам.
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                } catch (Exception ignored) {
                    Toast.makeText(this, "Не удалось скачать файл", Toast.LENGTH_LONG).show();
                }
            }
        });
        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (fileUploadCallback != null) {
                    fileUploadCallback.onReceiveValue(null);
                }
                fileUploadCallback = callback;
                Intent intent = params.createIntent();
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                // Гарантируем мультивыбор (галерея может отдавать несколько фото).
                intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                try {
                    startActivityForResult(
                            Intent.createChooser(intent, "Выберите фото документов"),
                            FILE_CHOOSER_REQUEST);
                } catch (android.content.ActivityNotFoundException e) {
                    Toast.makeText(MainActivity.this,
                            "Ни одно приложение не может выбрать файл", Toast.LENGTH_LONG).show();
                    fileUploadCallback = null;
                    return false;
                }
                return true;
            }

            @Override
            public void onProgressChanged(WebView view, int newProgress) {
                setTitle("MedReport — загрузка " + newProgress + "%");
                if (newProgress >= 100) {
                    setTitle("MedReport");
                }
            }
        });
        root.addView(webView, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        String saved = prefs().getString(KEY_URL, "");
        if (!saved.isEmpty()) {
            urlInput.setText(saved);
            load(saved);
        }
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS, MODE_PRIVATE);
    }

    /** Имя файла для скачивания: из Content-Disposition или из адреса. */
    private static String downloadName(String url, String contentDisposition, String mimeType) {
        String name = URLUtil.guessFileName(url, contentDisposition, mimeType);
        // FastAPI отдаёт имя как filename*=utf-8''... — раскодируем вручную.
        if (contentDisposition != null && contentDisposition.contains("filename*=")) {
            try {
                String[] parts = contentDisposition.split("''", 2);
                if (parts.length == 2) {
                    String decoded = java.net.URLDecoder.decode(parts[1], "UTF-8");
                    decoded = decoded.replaceAll("[\\\\/:*?\"<>|]", "").trim();
                    if (!decoded.isEmpty()) {
                        name = decoded;
                    }
                }
            } catch (Exception ignored) {
                // остаётся имя от guessFileName
            }
        }
        return name;
    }

    private void showConnectScreen() {
        webView.setVisibility(View.GONE);
        connectPanel.setVisibility(View.VISIBLE);
        setTitle("MedReport");
    }

    private void tryConnect() {
        String raw = urlInput.getText().toString().trim();
        if (raw.isEmpty()) {
            connectStatus.setText("Введите адрес сервера, например http://192.168.1.20:8000");
            return;
        }
        String normalized = normalize(raw);
        load(normalized);
    }

    /** Приводит адрес к формату http://хост:порт */
    static String normalize(String raw) {
        raw = raw.trim();
        if (!raw.startsWith("http://") && !raw.startsWith("https://")) {
            raw = "http://" + raw;
        }
        while (raw.endsWith("/")) {
            raw = raw.substring(0, raw.length() - 1);
        }
        return raw;
    }

    private void load(String url) {
        connectStatus.setText("");
        connectPanel.setVisibility(View.GONE);
        webView.setVisibility(View.VISIBLE);
        webView.loadUrl(url);
        prefs().edit().putString(KEY_URL, url).apply();
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == FILE_CHOOSER_REQUEST && fileUploadCallback != null) {
            Uri[] results = null;
            if (resultCode == RESULT_OK && data != null) {
                if (data.getClipData() != null && data.getClipData().getItemCount() > 0) {
                    // Пользователь выбрал несколько файлов.
                    int count = data.getClipData().getItemCount();
                    java.util.List<Uri> list = new java.util.ArrayList<>();
                    for (int i = 0; i < count; i++) {
                        Uri item = data.getClipData().getItemAt(i).getUri();
                        if (item != null) {
                            list.add(item);
                        }
                    }
                    if (!list.isEmpty()) {
                        results = list.toArray(new Uri[0]);
                    }
                } else {
                    Uri single = data.getData();
                    if (single != null) {
                        results = new Uri[]{single};
                    }
                }
            }
            fileUploadCallback.onReceiveValue(results);
            fileUploadCallback = null;
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onBackPressed() {
        if (webView.getVisibility() == View.VISIBLE && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.destroy();
        }
        super.onDestroy();
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
