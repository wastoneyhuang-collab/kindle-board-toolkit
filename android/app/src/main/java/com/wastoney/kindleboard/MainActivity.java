package com.wastoney.kindleboard;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.DatePickerDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Collections;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

public class MainActivity extends Activity {

    private static final int REQ_PICK_ICS = 1001;
    private static final int REQ_PICK_PHOTO = 1002;
    private static final int REQ_PICK_FRAME = 1003;
    private static final int DISCOVERY_PORT = 8089;
    private static final String DISCOVERY_MAGIC = "KINDLEBOARD_DISCOVER";

    private static final int C_BG = Color.parseColor("#F5F7FA");
    private static final int C_CARD = Color.parseColor("#FFFFFF");
    private static final int C_BORDER = Color.parseColor("#E3E8EF");
    private static final int C_TEXT = Color.parseColor("#1F2937");
    private static final int C_MUTED = Color.parseColor("#6B7280");
    private static final int C_BLUE = Color.parseColor("#1A73E8");
    private static final int C_BLUE_SOFT = Color.parseColor("#E8F0FE");
    private static final int C_GREEN = Color.parseColor("#188038");
    private static final int C_RED = Color.parseColor("#D93025");
    private static final int C_AMBER = Color.parseColor("#B06000");

    private static final String[] MOD_KEYS = {
            "perf", "token", "nextclass", "todo", "stock", "sticky", "note",
            "countdown", "music", "news", "frame"
    };
    private static final String[] MOD_LABELS = {
            "性能监控", "API / Token 用量", "课程显示", "日程 · 待办", "股票行情", "便签", "每日语录",
            "重要倒数日", "正在播放", "科技简讯", "墨水屏小相框"
    };
    private static final String[] NEWS_KEYS = {"tech", "github"};
    private static final String[] NEWS_LABELS = {"中文科技 RSS（IT之家 / 少数派）", "GitHub Trending 开源热榜"};

    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private SharedPreferences prefs;

    private String serverUrl = "";
    private JSONObject currentConfig = new JSONObject();
    private final List<JSONObject> todos = new ArrayList<>();

    // Header
    private TextView statusDot;
    private TextView statusText;

    // Tabs
    private LinearLayout tabTodoView;
    private LinearLayout tabBoardView;
    private LinearLayout tabNoteView;
    private Button[] tabButtons = new Button[3];
    private int activeTab = 0;

    // Tab 1: Todo
    private LinearLayout todoListContainer;

    // Tab 2: Board Edit
    private ImageView previewImage;
    private EditText cityEdit;
    private Spinner[] slotSpinners = new Spinner[3];
    private EditText stickyEdit;
    private EditText countdownTitleEdit;
    private TextView countdownDateText;
    private String countdownDateVal = "2027-01-15";
    private Spinner newsSourceSpinner;
    private TextView scheduleStatusText;

    // Tab 3: Note & Photo
    private EditText noteEdit;
    private TextView photoStatusText;
    private TextView frameStatusText;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences("kindleboard", MODE_PRIVATE);
        serverUrl = prefs.getString("server_url", "");

        setContentView(buildRootView());
        switchTab(0);
        connectOrDiscover();
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        io.shutdownNow();
    }

    // ---------- UI Builder ----------
    private int dp(int v) {
        return (int) TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    private GradientDrawable roundedBg(int fill, int stroke, int radiusDp) {
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(fill);
        gd.setCornerRadius(dp(radiusDp));
        if (stroke != 0) {
            gd.setStroke(dp(1), stroke);
        }
        return gd;
    }

    private View buildRootView() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(C_BG);

        // Top Header Bar
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setBackgroundColor(C_CARD);
        header.setPadding(dp(16), dp(14), dp(14), dp(14));
        header.setElevation(dp(2));

        LinearLayout titleCol = new LinearLayout(this);
        titleCol.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams tcLp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        titleCol.setLayoutParams(tcLp);

        TextView appTitle = new TextView(this);
        appTitle.setText("KindleBoard");
        appTitle.setTextSize(19);
        appTitle.setTypeface(Typeface.DEFAULT_BOLD);
        appTitle.setTextColor(C_TEXT);
        titleCol.addView(appTitle);

        LinearLayout statusRow = new LinearLayout(this);
        statusRow.setOrientation(LinearLayout.HORIZONTAL);
        statusRow.setGravity(Gravity.CENTER_VERTICAL);
        statusDot = new TextView(this);
        statusDot.setText("● ");
        statusDot.setTextSize(11);
        statusDot.setTextColor(C_AMBER);
        statusText = new TextView(this);
        statusText.setText("正在发现局域网电脑…");
        statusText.setTextSize(12);
        statusText.setTextColor(C_MUTED);
        statusRow.addView(statusDot);
        statusRow.addView(statusText);
        titleCol.addView(statusRow);
        header.addView(titleCol);

        Button btnAuto = makeSmallButton("自动连接", true);
        btnAuto.setOnClickListener(v -> {
            serverUrl = "";
            connectOrDiscover();
        });
        header.addView(btnAuto);

        Button btnIp = makeSmallButton("手动IP", false);
        LinearLayout.LayoutParams ipLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        ipLp.leftMargin = dp(6);
        btnIp.setLayoutParams(ipLp);
        btnIp.setOnClickListener(v -> showServerDialog());
        header.addView(btnIp);
        root.addView(header);

        // Scrollable Body Container
        ScrollView scroll = new ScrollView(this);
        LinearLayout.LayoutParams scLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
        scroll.setLayoutParams(scLp);

        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(14), dp(14), dp(14), dp(20));

        tabTodoView = buildTodoTab();
        tabBoardView = buildBoardTab();
        tabNoteView = buildNoteTab();

        body.addView(tabTodoView);
        body.addView(tabBoardView);
        body.addView(tabNoteView);
        scroll.addView(body);
        root.addView(scroll);

        // Bottom Navigation Bar
        LinearLayout nav = new LinearLayout(this);
        nav.setOrientation(LinearLayout.HORIZONTAL);
        nav.setBackgroundColor(C_CARD);
        nav.setPadding(dp(8), dp(8), dp(8), dp(10));
        nav.setElevation(dp(6));

        // 适配 Android 15+ Edge-to-Edge：自动避让顶部状态栏与底部导航手势条
        final int headerTopBase = dp(14);
        final int navBottomBase = dp(10);
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            int topInset;
            int bottomInset;
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets sb = insets.getInsets(
                        WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                topInset = sb.top;
                bottomInset = sb.bottom;
            } else {
                topInset = insets.getSystemWindowInsetTop();
                bottomInset = insets.getSystemWindowInsetBottom();
            }
            header.setPadding(dp(16), headerTopBase + topInset, dp(14), dp(14));
            nav.setPadding(dp(8), dp(8), dp(8), navBottomBase + bottomInset);
            return insets;
        });

        String[] names = {"日程 DDL", "看板与课表", "语录与配图"};
        for (int i = 0; i < 3; i++) {
            final int idx = i;
            Button b = new Button(this);
            b.setText(names[i]);
            b.setAllCaps(false);
            b.setTextSize(13);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(40), 1f);
            lp.setMargins(dp(4), 0, dp(4), 0);
            b.setLayoutParams(lp);
            b.setOnClickListener(v -> switchTab(idx));
            tabButtons[i] = b;
            nav.addView(b);
        }
        root.addView(nav);
        return root;
    }

    private LinearLayout makeCard(String title) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(roundedBg(C_CARD, C_BORDER, 14));
        card.setPadding(dp(16), dp(14), dp(16), dp(16));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(12);
        card.setLayoutParams(lp);

        if (title != null && !title.isEmpty()) {
            TextView tv = new TextView(this);
            tv.setText(title);
            tv.setTextSize(15);
            tv.setTypeface(Typeface.DEFAULT_BOLD);
            tv.setTextColor(C_TEXT);
            LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            tlp.bottomMargin = dp(10);
            tv.setLayoutParams(tlp);
            card.addView(tv);
        }
        return card;
    }

    private Button makePrimaryButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextColor(Color.WHITE);
        b.setTextSize(14);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setBackground(roundedBg(C_BLUE, 0, 10));
        b.setPadding(dp(16), dp(10), dp(16), dp(10));
        return b;
    }

    private Button makeSmallButton(String text, boolean accent) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(12);
        b.setTextColor(accent ? Color.WHITE : C_BLUE);
        b.setBackground(roundedBg(accent ? C_BLUE : C_BLUE_SOFT, 0, 8));
        b.setPadding(dp(12), dp(6), dp(12), dp(6));
        b.setMinHeight(0);
        b.setMinimumHeight(dp(34));
        return b;
    }

    private EditText makeEdit(String hint, int lines) {
        EditText et = new EditText(this);
        et.setHint(hint);
        et.setTextSize(14);
        et.setTextColor(C_TEXT);
        et.setHintTextColor(C_MUTED);
        et.setBackground(roundedBg(C_BG, C_BORDER, 10));
        et.setPadding(dp(12), dp(10), dp(12), dp(10));
        if (lines > 1) {
            et.setMinLines(lines);
            et.setGravity(Gravity.TOP | Gravity.START);
        } else {
            et.setSingleLine(true);
        }
        return et;
    }

    private LinearLayout buildTodoTab() {
        LinearLayout wrap = new LinearLayout(this);
        wrap.setOrientation(LinearLayout.VERTICAL);

        LinearLayout topActions = new LinearLayout(this);
        topActions.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams tap = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tap.bottomMargin = dp(12);
        topActions.setLayoutParams(tap);

        Button btnAdd = makePrimaryButton("+ 添加日程 / DDL");
        btnAdd.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        btnAdd.setOnClickListener(v -> showAddTodoDialog());
        topActions.addView(btnAdd);

        Button btnRefresh = makeSmallButton("刷新", false);
        LinearLayout.LayoutParams rlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT);
        rlp.leftMargin = dp(8);
        btnRefresh.setLayoutParams(rlp);
        btnRefresh.setOnClickListener(v -> loadState());
        topActions.addView(btnRefresh);
        wrap.addView(topActions);

        LinearLayout card = makeCard("我的日程与待办（自动按倒计时排序）");
        todoListContainer = new LinearLayout(this);
        todoListContainer.setOrientation(LinearLayout.VERTICAL);
        card.addView(todoListContainer);
        wrap.addView(card);
        return wrap;
    }

    private LinearLayout buildBoardTab() {
        LinearLayout wrap = new LinearLayout(this);
        wrap.setOrientation(LinearLayout.VERTICAL);

        // Live Preview Card
        LinearLayout prevCard = makeCard("Kindle 800×600 实时预览");
        previewImage = new ImageView(this);
        previewImage.setAdjustViewBounds(true);
        previewImage.setScaleType(ImageView.ScaleType.FIT_CENTER);
        previewImage.setBackground(roundedBg(Color.WHITE, C_BORDER, 8));
        previewImage.setPadding(dp(4), dp(4), dp(4), dp(4));
        LinearLayout.LayoutParams ilp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(240));
        ilp.bottomMargin = dp(10);
        previewImage.setLayoutParams(ilp);
        prevCard.addView(previewImage);

        Button btnPrev = makeSmallButton("刷新实时预览图", false);
        btnPrev.setOnClickListener(v -> loadPreviewImage());
        prevCard.addView(btnPrev);
        wrap.addView(prevCard);

        // Layout Editor Card
        LinearLayout layoutCard = makeCard("右侧三格模块与基础设置");
        String[] slotNames = {"右上格", "右中格", "右下格"};
        ArrayAdapter<String> adapter = new ArrayAdapter<>(this,
                android.R.layout.simple_spinner_dropdown_item, MOD_LABELS);
        for (int i = 0; i < 3; i++) {
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            LinearLayout.LayoutParams rlp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            rlp.bottomMargin = dp(8);
            row.setLayoutParams(rlp);

            TextView lbl = new TextView(this);
            lbl.setText(slotNames[i]);
            lbl.setTextSize(14);
            lbl.setTextColor(C_TEXT);
            lbl.setLayoutParams(new LinearLayout.LayoutParams(dp(64), ViewGroup.LayoutParams.WRAP_CONTENT));
            row.addView(lbl);

            Spinner sp = new Spinner(this);
            sp.setAdapter(adapter);
            sp.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            slotSpinners[i] = sp;
            row.addView(sp);
            layoutCard.addView(row);
        }

        TextView cityLbl = new TextView(this);
        cityLbl.setText("天气显示城市");
        cityLbl.setTextSize(13);
        cityLbl.setTextColor(C_MUTED);
        layoutCard.addView(cityLbl);
        cityEdit = makeEdit("例如：福州", 1);
        LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        clp.topMargin = dp(4);
        clp.bottomMargin = dp(10);
        cityEdit.setLayoutParams(clp);
        layoutCard.addView(cityEdit);

        TextView stickyLbl = new TextView(this);
        stickyLbl.setText("便签内容（当右侧选「便签」时展示）");
        stickyLbl.setTextSize(13);
        stickyLbl.setTextColor(C_MUTED);
        layoutCard.addView(stickyLbl);
        stickyEdit = makeEdit("写一句便签提醒…", 2);
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        slp.topMargin = dp(4);
        slp.bottomMargin = dp(12);
        stickyEdit.setLayoutParams(slp);
        layoutCard.addView(stickyEdit);

        Button btnSaveLayout = makePrimaryButton("保存布局与模块设置");
        btnSaveLayout.setOnClickListener(v -> saveBoardLayout());
        layoutCard.addView(btnSaveLayout);
        wrap.addView(layoutCard);

        // v1.7 Extra Modules Card (Countdown / News / Music quick toggle)
        LinearLayout extraCard = makeCard("个性模块设置（倒数日 / 简讯 / 音乐）");
        TextView cdLbl = new TextView(this);
        cdLbl.setText("重要倒数日标题");
        cdLbl.setTextSize(13);
        cdLbl.setTextColor(C_MUTED);
        extraCard.addView(cdLbl);
        countdownTitleEdit = makeEdit("例如：寒假放假 / 模电期末考", 1);
        LinearLayout.LayoutParams cdlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cdlp.topMargin = dp(4);
        cdlp.bottomMargin = dp(8);
        countdownTitleEdit.setLayoutParams(cdlp);
        extraCard.addView(countdownTitleEdit);

        LinearLayout cdRow = new LinearLayout(this);
        cdRow.setOrientation(LinearLayout.HORIZONTAL);
        cdRow.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams cdrlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cdrlp.bottomMargin = dp(10);
        cdRow.setLayoutParams(cdrlp);

        countdownDateText = new TextView(this);
        countdownDateText.setText("目标日期：" + countdownDateVal);
        countdownDateText.setTextSize(13);
        countdownDateText.setTextColor(C_TEXT);
        countdownDateText.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        cdRow.addView(countdownDateText);

        Button btnPickCd = makeSmallButton("选日期", false);
        btnPickCd.setOnClickListener(v -> {
            Calendar c = Calendar.getInstance();
            new DatePickerDialog(this, (view, y, m, day) -> {
                countdownDateVal = String.format(Locale.US, "%04d-%02d-%02d", y, m + 1, day);
                countdownDateText.setText("目标日期：" + countdownDateVal);
            }, c.get(Calendar.YEAR), c.get(Calendar.MONTH), c.get(Calendar.DAY_OF_MONTH)).show();
        });
        cdRow.addView(btnPickCd);
        extraCard.addView(cdRow);

        TextView newsLbl = new TextView(this);
        newsLbl.setText("科技简讯数据源");
        newsLbl.setTextSize(13);
        newsLbl.setTextColor(C_MUTED);
        extraCard.addView(newsLbl);
        newsSourceSpinner = new Spinner(this);
        newsSourceSpinner.setAdapter(new ArrayAdapter<>(this,
                android.R.layout.simple_spinner_dropdown_item, NEWS_LABELS));
        LinearLayout.LayoutParams nslp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        nslp.bottomMargin = dp(10);
        newsSourceSpinner.setLayoutParams(nslp);
        extraCard.addView(newsSourceSpinner);

        LinearLayout extraBtns = new LinearLayout(this);
        extraBtns.setOrientation(LinearLayout.HORIZONTAL);
        Button btnSaveExtra = makePrimaryButton("保存个性设置");
        btnSaveExtra.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        btnSaveExtra.setOnClickListener(v -> saveBoardLayout());
        extraBtns.addView(btnSaveExtra);

        Button btnMedia = makeSmallButton("音乐 播放/暂停", false);
        LinearLayout.LayoutParams mlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT);
        mlp.leftMargin = dp(8);
        btnMedia.setLayoutParams(mlp);
        btnMedia.setOnClickListener(v -> toggleMediaRemote());
        extraBtns.addView(btnMedia);
        extraCard.addView(extraBtns);
        wrap.addView(extraCard);

        // Schedule (.ics) Import Card
        LinearLayout icsCard = makeCard("课表导入（WakeUp / .ics 日历）");
        scheduleStatusText = new TextView(this);
        scheduleStatusText.setText("正在读取课表状态…");
        scheduleStatusText.setTextSize(13);
        scheduleStatusText.setTextColor(C_MUTED);
        LinearLayout.LayoutParams iclp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        iclp.bottomMargin = dp(10);
        scheduleStatusText.setLayoutParams(iclp);
        icsCard.addView(scheduleStatusText);

        Button btnIcs = makeSmallButton("选择 .ics 文件导入课表", true);
        btnIcs.setOnClickListener(v -> pickFile(REQ_PICK_ICS, "*/*"));
        icsCard.addView(btnIcs);
        wrap.addView(icsCard);
        return wrap;
    }

    private LinearLayout buildNoteTab() {
        LinearLayout wrap = new LinearLayout(this);
        wrap.setOrientation(LinearLayout.VERTICAL);

        LinearLayout noteCard = makeCard("每日语录");
        noteEdit = makeEdit("输入想在 Kindle 上显示的语录…", 4);
        LinearLayout.LayoutParams nlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        nlp.bottomMargin = dp(12);
        noteEdit.setLayoutParams(nlp);
        noteCard.addView(noteEdit);

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        Button btnSave = makePrimaryButton("保存语录");
        btnSave.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        btnSave.setOnClickListener(v -> saveNote());
        row.addView(btnSave);

        Button btnRoll = makeSmallButton("换一句", false);
        LinearLayout.LayoutParams rlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT);
        rlp.leftMargin = dp(8);
        btnRoll.setLayoutParams(rlp);
        btnRoll.setOnClickListener(v -> refreshNoteRemote());
        row.addView(btnRoll);
        noteCard.addView(row);
        wrap.addView(noteCard);

        LinearLayout photoCard = makeCard("右下角配图（自动裁成 160×160 正方形）");
        photoStatusText = new TextView(this);
        photoStatusText.setText("当前使用：默认配图");
        photoStatusText.setTextSize(13);
        photoStatusText.setTextColor(C_MUTED);
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        plp.bottomMargin = dp(12);
        photoStatusText.setLayoutParams(plp);
        photoCard.addView(photoStatusText);

        LinearLayout prow = new LinearLayout(this);
        prow.setOrientation(LinearLayout.HORIZONTAL);
        Button btnPick = makePrimaryButton("从相册更换配图");
        btnPick.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        btnPick.setOnClickListener(v -> pickFile(REQ_PICK_PHOTO, "image/*"));
        prow.addView(btnPick);

        Button btnReset = makeSmallButton("恢复默认", false);
        LinearLayout.LayoutParams rslp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT);
        rslp.leftMargin = dp(8);
        btnReset.setLayoutParams(rslp);
        btnReset.setOnClickListener(v -> resetPhoto());
        prow.addView(btnReset);
        photoCard.addView(prow);
        wrap.addView(photoCard);

        // v1.7 E-Ink Dithered Photo Frame Card
        LinearLayout frameCard = makeCard("墨水屏小相框（黑白像素抖动摆件）");
        frameStatusText = new TextView(this);
        frameStatusText.setText("当前使用：默认相框图");
        frameStatusText.setTextSize(13);
        frameStatusText.setTextColor(C_MUTED);
        LinearLayout.LayoutParams flp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        flp.bottomMargin = dp(12);
        frameStatusText.setLayoutParams(flp);
        frameCard.addView(frameStatusText);

        LinearLayout frow = new LinearLayout(this);
        frow.setOrientation(LinearLayout.HORIZONTAL);
        Button btnPickFrame = makePrimaryButton("上传相框照片");
        btnPickFrame.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        btnPickFrame.setOnClickListener(v -> pickFile(REQ_PICK_FRAME, "image/*"));
        frow.addView(btnPickFrame);

        Button btnResetFrame = makeSmallButton("恢复默认", false);
        LinearLayout.LayoutParams rflp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT);
        rflp.leftMargin = dp(8);
        btnResetFrame.setLayoutParams(rflp);
        btnResetFrame.setOnClickListener(v -> resetFrame());
        frow.addView(btnResetFrame);
        frameCard.addView(frow);
        wrap.addView(frameCard);
        return wrap;
    }

    private void switchTab(int idx) {
        activeTab = idx;
        tabTodoView.setVisibility(idx == 0 ? View.VISIBLE : View.GONE);
        tabBoardView.setVisibility(idx == 1 ? View.VISIBLE : View.GONE);
        tabNoteView.setVisibility(idx == 2 ? View.VISIBLE : View.GONE);
        for (int i = 0; i < 3; i++) {
            boolean sel = (i == idx);
            tabButtons[i].setTextColor(sel ? C_BLUE : C_MUTED);
            tabButtons[i].setTypeface(sel ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);
            tabButtons[i].setBackground(roundedBg(sel ? C_BLUE_SOFT : Color.TRANSPARENT, 0, 10));
        }
        if (idx == 1 && !serverUrl.isEmpty()) {
            loadPreviewImage();
        }
    }

    // ---------- Connection & UDP Auto-Discovery ----------
    private void connectOrDiscover() {
        setStatus("正在连接看板电脑…", C_AMBER);
        io.execute(() -> {
            if (!serverUrl.isEmpty() && pingServer(serverUrl)) {
                ui.post(() -> {
                    setStatus("已连接 · " + serverUrl.replace("http://", ""), C_GREEN);
                    loadState();
                });
                return;
            }
            ui.post(() -> setStatus("正在局域网广播发现 (UDP :8089)…", C_AMBER));
            String found = discoverUdp();
            if (found == null) {
                ui.post(() -> setStatus("广播未响应，正在扫描局域网 (:8088)…", C_AMBER));
                found = scanLanHttp(8088);
            }
            if (found != null) {
                serverUrl = found;
                prefs.edit().putString("server_url", serverUrl).apply();
                ui.post(() -> {
                    setStatus("已自动连接 · " + serverUrl.replace("http://", ""), C_GREEN);
                    loadState();
                });
            } else {
                ui.post(() -> setStatus("未自动发现（电脑接有线可点「手动IP」输入控制台顶部地址）", C_RED));
            }
        });
    }

    private String getPhoneLanPrefix() {
        try {
            for (NetworkInterface nif : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!nif.isUp() || nif.isLoopback()) continue;
                for (InetAddress addr : Collections.list(nif.getInetAddresses())) {
                    if (addr instanceof Inet4Address && !addr.isLoopbackAddress()) {
                        String ip = addr.getHostAddress();
                        if (ip != null && (ip.startsWith("192.168.") || ip.startsWith("10.") || ip.startsWith("172."))) {
                            int lastDot = ip.lastIndexOf('.');
                            if (lastDot > 0) return ip.substring(0, lastDot + 1);
                        }
                    }
                }
            }
        } catch (Exception ignored) {
        }
        return null;
    }

    private String scanLanHttp(int port) {
        String prefix = getPhoneLanPrefix();
        if (prefix == null) return null;
        ExecutorService pool = Executors.newFixedThreadPool(48);
        AtomicReference<String> hit = new AtomicReference<>(null);
        CountDownLatch latch = new CountDownLatch(254);
        for (int i = 1; i <= 254; i++) {
            final String candidate = "http://" + prefix + i + ":" + port;
            pool.execute(() -> {
                try {
                    if (hit.get() != null) return;
                    HttpURLConnection conn = (HttpURLConnection) new URL(candidate + "/api/layout.json").openConnection();
                    conn.setConnectTimeout(450);
                    conn.setReadTimeout(450);
                    try {
                        if (conn.getResponseCode() == 200) {
                            hit.compareAndSet(null, candidate);
                        }
                    } finally {
                        conn.disconnect();
                    }
                } catch (Exception ignored) {
                } finally {
                    latch.countDown();
                }
            });
        }
        try {
            latch.await(4, TimeUnit.SECONDS);
        } catch (InterruptedException ignored) {
        } finally {
            pool.shutdownNow();
        }
        return hit.get();
    }

    private boolean pingServer(String base) {
        HttpURLConnection conn = null;
        try {
            conn = (HttpURLConnection) new URL(base + "/api/layout.json").openConnection();
            conn.setConnectTimeout(1500);
            conn.setReadTimeout(1500);
            return conn.getResponseCode() == 200;
        } catch (Exception e) {
            return false;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private String discoverUdp() {
        DatagramSocket sock = null;
        try {
            sock = new DatagramSocket();
            sock.setBroadcast(true);
            sock.setSoTimeout(1200);
            byte[] req = DISCOVERY_MAGIC.getBytes(StandardCharsets.UTF_8);
            InetAddress bc = InetAddress.getByName("255.255.255.255");
            byte[] buf = new byte[512];
            for (int i = 0; i < 2; i++) {
                sock.send(new DatagramPacket(req, req.length, bc, DISCOVERY_PORT));
                try {
                    DatagramPacket resp = new DatagramPacket(buf, buf.length);
                    sock.receive(resp);
                    String body = new String(resp.getData(), 0, resp.getLength(), StandardCharsets.UTF_8);
                    JSONObject obj = new JSONObject(body);
                    if ("kindleboard".equals(obj.optString("service"))) {
                        int port = obj.optInt("port", 8088);
                        return "http://" + resp.getAddress().getHostAddress() + ":" + port;
                    }
                } catch (Exception ignored) {
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (sock != null) sock.close();
        }
        return null;
    }

    private void showServerDialog() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(20), dp(14), dp(20), dp(4));

        EditText et = makeEdit("例如：192.168.10.125:8088", 1);
        et.setText(serverUrl.replace("http://", ""));
        box.addView(et);

        new AlertDialog.Builder(this)
                .setTitle("连接看板电脑")
                .setMessage("同 Wi-Fi 下可点「自动发现」，也可手动输入电脑局域网 IP：")
                .setView(box)
                .setPositiveButton("连接", (d, w) -> {
                    String raw = et.getText().toString().trim();
                    if (raw.isEmpty()) return;
                    if (!raw.startsWith("http://") && !raw.startsWith("https://")) {
                        raw = "http://" + raw;
                    }
                    if (!raw.substring(7).contains(":")) {
                        raw = raw + ":8088";
                    }
                    serverUrl = raw.replaceAll("/+$", "");
                    prefs.edit().putString("server_url", serverUrl).apply();
                    connectOrDiscover();
                })
                .setNeutralButton("自动发现", (d, w) -> {
                    serverUrl = "";
                    connectOrDiscover();
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void setStatus(String text, int dotColor) {
        statusDot.setTextColor(dotColor);
        statusText.setText(text);
    }

    // ---------- REST Helpers ----------
    private String httpGet(String path) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(serverUrl + path).openConnection();
        conn.setConnectTimeout(4000);
        conn.setReadTimeout(6000);
        try (InputStream in = conn.getInputStream()) {
            return new String(readAll(in), StandardCharsets.UTF_8);
        } finally {
            conn.disconnect();
        }
    }

    private String httpPost(String path, byte[] body, String contentType) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(serverUrl + path).openConnection();
        conn.setRequestMethod("POST");
        conn.setDoOutput(true);
        conn.setConnectTimeout(5000);
        conn.setReadTimeout(10000);
        conn.setRequestProperty("Content-Type", contentType);
        try (OutputStream out = conn.getOutputStream()) {
            out.write(body);
        }
        int code = conn.getResponseCode();
        InputStream in = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
        String resp = in != null ? new String(readAll(in), StandardCharsets.UTF_8) : "";
        conn.disconnect();
        if (code >= 400) {
            throw new Exception("HTTP " + code + " " + resp);
        }
        return resp;
    }

    private byte[] readAll(InputStream in) throws Exception {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) > 0) {
            bos.write(buf, 0, n);
        }
        return bos.toByteArray();
    }

    // ---------- State & Actions ----------
    private void loadState() {
        if (serverUrl.isEmpty()) return;
        io.execute(() -> {
            try {
                JSONObject st = new JSONObject(httpGet("/api/state"));
                JSONObject cfg = st.optJSONObject("config");
                if (cfg != null) currentConfig = cfg;
                JSONArray arr = st.optJSONArray("todos");
                List<JSONObject> list = new ArrayList<>();
                if (arr != null) {
                    for (int i = 0; i < arr.length(); i++) {
                        list.add(arr.getJSONObject(i));
                    }
                }
                String note = st.optString("note", "");
                JSONObject sched = st.optJSONObject("schedule");
                boolean hasCustom = st.optBoolean("has_custom_photo", false);
                boolean hasFrame = st.optBoolean("has_custom_frame", false);

                ui.post(() -> {
                    todos.clear();
                    todos.addAll(list);
                    renderTodoList();
                    populateBoardForm(cfg, sched);
                    noteEdit.setText(note);
                    photoStatusText.setText(hasCustom ? "当前使用：自定义配图（photo.png）" : "当前使用：内置默认配图");
                    frameStatusText.setText(hasFrame ? "当前使用：自定义相框照片（frame.png）" : "当前使用：默认相框图");
                    if (activeTab == 1) loadPreviewImage();
                });
            } catch (Exception e) {
                ui.post(() -> toast("读取状态失败：" + e.getMessage()));
            }
        });
    }

    private void populateBoardForm(JSONObject cfg, JSONObject sched) {
        if (cfg != null) {
            cityEdit.setText(cfg.optString("city", ""));
            stickyEdit.setText(cfg.optString("sticky", ""));
            JSONArray right = cfg.optJSONArray("right");
            for (int i = 0; i < 3; i++) {
                String mod = "perf";
                if (right != null && i < right.length()) {
                    JSONObject slot = right.optJSONObject(i);
                    if (slot != null) mod = slot.optString("module", "perf");
                }
                int idx = 0;
                for (int k = 0; k < MOD_KEYS.length; k++) {
                    if (MOD_KEYS[k].equals(mod)) {
                        idx = k;
                        break;
                    }
                }
                slotSpinners[i].setSelection(idx);
            }
            JSONObject cd = cfg.optJSONObject("countdown");
            if (cd != null) {
                countdownTitleEdit.setText(cd.optString("title", "寒假放假"));
                countdownDateVal = cd.optString("date", "2027-01-15");
                countdownDateText.setText("目标日期：" + countdownDateVal);
            }
            JSONObject nw = cfg.optJSONObject("news");
            String nsrc = nw != null ? nw.optString("source", "tech") : "tech";
            newsSourceSpinner.setSelection("github".equals(nsrc) ? 1 : 0);
        }
        if (sched != null && sched.optBoolean("exists")) {
            int ev = sched.optInt("events", 0);
            JSONArray cs = sched.optJSONArray("courses");
            int cCount = cs != null ? cs.length() : 0;
            int tw = sched.optInt("this_week", 0);
            scheduleStatusText.setText("已载入 " + ev + " 条事件 · " + cCount + " 门课 · 本周 " + tw + " 节");
        } else {
            scheduleStatusText.setText("尚未导入课表，可从 WakeUp 导出 .ics 后在此上传。");
        }
    }

    private void renderTodoList() {
        todoListContainer.removeAllViews();
        if (todos.isEmpty()) {
            TextView empty = new TextView(this);
            empty.setText("还没有日程，点上方「+ 添加日程 / DDL」创建吧。");
            empty.setTextSize(13);
            empty.setTextColor(C_MUTED);
            empty.setPadding(0, dp(8), 0, dp(8));
            todoListContainer.addView(empty);
            return;
        }
        for (int i = 0; i < todos.size(); i++) {
            final int index = i;
            JSONObject it = todos.get(i);
            String title = it.optString("title", "");
            String due = it.optString("due", "");
            boolean done = it.optBoolean("done", false);

            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(dp(4), dp(8), dp(4), dp(8));

            CheckBox cb = new CheckBox(this);
            cb.setChecked(done);
            cb.setOnCheckedChangeListener((b, isChecked) -> {
                try {
                    todos.get(index).put("done", isChecked);
                    pushTodos();
                } catch (Exception ignored) {
                }
            });
            row.addView(cb);

            LinearLayout col = new LinearLayout(this);
            col.setOrientation(LinearLayout.VERTICAL);
            col.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

            TextView tvTitle = new TextView(this);
            tvTitle.setText(title);
            tvTitle.setTextSize(15);
            tvTitle.setTextColor(done ? C_MUTED : C_TEXT);
            col.addView(tvTitle);

            if (!due.isEmpty()) {
                TextView tvDue = new TextView(this);
                String badge = dueBadgeText(due);
                tvDue.setText("截止 " + due + (badge.isEmpty() ? "" : "  ·  " + badge));
                tvDue.setTextSize(12);
                tvDue.setTextColor(done ? C_MUTED : (badge.contains("今天") || badge.contains("逾期") ? C_RED : C_BLUE));
                col.addView(tvDue);
            }
            row.addView(col);

            Button del = makeSmallButton("删", false);
            del.setTextColor(C_RED);
            del.setBackground(roundedBg(Color.parseColor("#FCE8E6"), 0, 8));
            del.setOnClickListener(v -> {
                todos.remove(index);
                renderTodoList();
                pushTodos();
            });
            row.addView(del);

            todoListContainer.addView(row);
            if (i < todos.size() - 1) {
                View div = new View(this);
                div.setBackgroundColor(C_BORDER);
                div.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(1)));
                todoListContainer.addView(div);
            }
        }
    }

    private String dueBadgeText(String dueStr) {
        try {
            SimpleDateFormat sdf = new SimpleDateFormat("yyyy-MM-dd", Locale.US);
            Date dueD = sdf.parse(dueStr);
            Date todayD = sdf.parse(sdf.format(new Date()));
            if (dueD == null || todayD == null) return "";
            long diff = (dueD.getTime() - todayD.getTime()) / (24L * 3600 * 1000);
            if (diff < 0) return "已逾期";
            if (diff == 0) return "今天";
            if (diff == 1) return "明天";
            return "剩 " + diff + " 天";
        } catch (Exception e) {
            return "";
        }
    }

    private void showAddTodoDialog() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(20), dp(12), dp(20), dp(4));

        EditText etTitle = makeEdit("例如：嵌入式实验报告", 1);
        etTitle.setInputType(InputType.TYPE_CLASS_TEXT);
        box.addView(etTitle);

        final String[] pickedDue = {""};
        TextView tvDate = new TextView(this);
        tvDate.setText("截止日期：未设置（可选）");
        tvDate.setTextSize(13);
        tvDate.setTextColor(C_MUTED);
        LinearLayout.LayoutParams dlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        dlp.topMargin = dp(12);
        dlp.bottomMargin = dp(6);
        tvDate.setLayoutParams(dlp);
        box.addView(tvDate);

        LinearLayout dRow = new LinearLayout(this);
        dRow.setOrientation(LinearLayout.HORIZONTAL);
        Button btnPickDate = makeSmallButton("选择日期", false);
        btnPickDate.setOnClickListener(v -> {
            Calendar c = Calendar.getInstance();
            new DatePickerDialog(this, (view, y, m, day) -> {
                pickedDue[0] = String.format(Locale.US, "%04d-%02d-%02d", y, m + 1, day);
                tvDate.setText("截止日期：" + pickedDue[0] + "（" + dueBadgeText(pickedDue[0]) + "）");
            }, c.get(Calendar.YEAR), c.get(Calendar.MONTH), c.get(Calendar.DAY_OF_MONTH)).show();
        });
        dRow.addView(btnPickDate);

        Button btnClear = makeSmallButton("清除日期", false);
        LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        clp.leftMargin = dp(8);
        btnClear.setLayoutParams(clp);
        btnClear.setOnClickListener(v -> {
            pickedDue[0] = "";
            tvDate.setText("截止日期：未设置（可选）");
        });
        dRow.addView(btnClear);
        box.addView(dRow);

        new AlertDialog.Builder(this)
                .setTitle("添加日程 / DDL")
                .setView(box)
                .setPositiveButton("添加", (d, w) -> {
                    String title = etTitle.getText().toString().trim();
                    if (title.isEmpty()) {
                        toast("请输入事项内容");
                        return;
                    }
                    try {
                        JSONObject item = new JSONObject();
                        item.put("title", title);
                        item.put("due", pickedDue[0]);
                        item.put("done", false);
                        todos.add(0, item);
                        renderTodoList();
                        pushTodos();
                    } catch (Exception ignored) {
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void pushTodos() {
        if (serverUrl.isEmpty()) {
            toast("尚未连接看板电脑");
            return;
        }
        io.execute(() -> {
            try {
                JSONArray arr = new JSONArray();
                for (JSONObject it : todos) arr.put(it);
                JSONObject patch = new JSONObject();
                patch.put("todo", arr);
                httpPost("/api/config", patch.toString().getBytes(StandardCharsets.UTF_8), "application/json");
                ui.post(() -> toast("日程已同步，Kindle 30 秒内自动刷新"));
            } catch (Exception e) {
                ui.post(() -> toast("同步失败：" + e.getMessage()));
            }
        });
    }

    private void saveBoardLayout() {
        if (serverUrl.isEmpty()) {
            toast("尚未连接看板电脑");
            return;
        }
        io.execute(() -> {
            try {
                JSONObject cfg = new JSONObject(currentConfig.toString());
                String city = cityEdit.getText().toString().trim();
                if (!city.isEmpty()) cfg.put("city", city);
                cfg.put("sticky", stickyEdit.getText().toString().trim());
                JSONArray right = new JSONArray();
                for (int i = 0; i < 3; i++) {
                    JSONObject slot = new JSONObject();
                    slot.put("module", MOD_KEYS[slotSpinners[i].getSelectedItemPosition()]);
                    right.put(slot);
                }
                cfg.put("right", right);
                JSONObject cd = new JSONObject();
                cd.put("title", countdownTitleEdit.getText().toString().trim());
                cd.put("date", countdownDateVal);
                cfg.put("countdown", cd);
                JSONObject nw = new JSONObject();
                nw.put("source", NEWS_KEYS[newsSourceSpinner.getSelectedItemPosition()]);
                cfg.put("news", nw);
                httpPost("/api/config", cfg.toString().getBytes(StandardCharsets.UTF_8), "application/json");
                currentConfig = cfg;
                ui.post(() -> {
                    toast("看板布局已保存");
                    loadPreviewImage();
                });
            } catch (Exception e) {
                ui.post(() -> toast("保存失败：" + e.getMessage()));
            }
        });
    }

    private void loadPreviewImage() {
        if (serverUrl.isEmpty()) return;
        io.execute(() -> {
            HttpURLConnection conn = null;
            try {
                conn = (HttpURLConnection) new URL(serverUrl + "/board.png?t=" + System.currentTimeMillis()).openConnection();
                conn.setConnectTimeout(4000);
                conn.setReadTimeout(6000);
                byte[] bytes = readAll(conn.getInputStream());
                Bitmap bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.length);
                if (bmp != null) {
                    ui.post(() -> previewImage.setImageBitmap(bmp));
                }
            } catch (Exception ignored) {
            } finally {
                if (conn != null) conn.disconnect();
            }
        });
    }

    private void saveNote() {
        String txt = noteEdit.getText().toString().trim();
        if (TextUtils.isEmpty(txt)) {
            toast("语录不能为空");
            return;
        }
        io.execute(() -> {
            try {
                JSONObject obj = new JSONObject();
                obj.put("text", txt);
                httpPost("/api/note", obj.toString().getBytes(StandardCharsets.UTF_8), "application/json");
                ui.post(() -> toast("语录已保存并同步"));
            } catch (Exception e) {
                ui.post(() -> toast("保存失败：" + e.getMessage()));
            }
        });
    }

    private void refreshNoteRemote() {
        io.execute(() -> {
            try {
                JSONObject obj = new JSONObject(httpGet("/api/refresh_note"));
                String n = obj.optString("note", "");
                ui.post(() -> {
                    if (!n.isEmpty()) noteEdit.setText(n);
                    toast("已换一句新语录");
                });
            } catch (Exception e) {
                ui.post(() -> toast("换句失败：" + e.getMessage()));
            }
        });
    }

    private void resetPhoto() {
        io.execute(() -> {
            try {
                httpPost("/api/photo/reset", "{}".getBytes(StandardCharsets.UTF_8), "application/json");
                ui.post(() -> {
                    photoStatusText.setText("当前使用：内置默认配图");
                    toast("已恢复默认配图");
                });
            } catch (Exception e) {
                ui.post(() -> toast("恢复失败：" + e.getMessage()));
            }
        });
    }

    private void resetFrame() {
        io.execute(() -> {
            try {
                httpPost("/api/frame/reset", "{}".getBytes(StandardCharsets.UTF_8), "application/json");
                ui.post(() -> {
                    frameStatusText.setText("当前使用：默认相框图");
                    toast("已恢复默认相框图");
                });
            } catch (Exception e) {
                ui.post(() -> toast("恢复失败：" + e.getMessage()));
            }
        });
    }

    private void toggleMediaRemote() {
        io.execute(() -> {
            try {
                httpGet("/api/media/toggle");
                ui.post(() -> {
                    toast("已切换电脑媒体 播放/暂停");
                    loadPreviewImage();
                });
            } catch (Exception e) {
                ui.post(() -> toast("切换失败：" + e.getMessage()));
            }
        });
    }

    private void pickFile(int reqCode, String mime) {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType(mime);
        startActivityForResult(intent, reqCode);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (resultCode != RESULT_OK || data == null || data.getData() == null) return;
        Uri uri = data.getData();
        if (requestCode == REQ_PICK_ICS) {
            uploadUri(uri, "/api/upload/ics", "text/calendar; charset=utf-8", "课表导入成功！");
        } else if (requestCode == REQ_PICK_PHOTO) {
            uploadUri(uri, "/api/photo", "application/octet-stream", "自定义配图已更新！");
        } else if (requestCode == REQ_PICK_FRAME) {
            uploadUri(uri, "/api/frame", "application/octet-stream", "墨水屏相框照片已更新！");
        }
    }

    private void uploadUri(Uri uri, String endpoint, String contentType, String okMsg) {
        if (serverUrl.isEmpty()) {
            toast("尚未连接看板电脑");
            return;
        }
        toast("正在上传…");
        io.execute(() -> {
            try (InputStream in = getContentResolver().openInputStream(uri)) {
                if (in == null) throw new Exception("无法读取所选文件");
                byte[] bytes = readAll(in);
                httpPost(endpoint, bytes, contentType);
                ui.post(() -> {
                    toast(okMsg);
                    loadState();
                });
            } catch (Exception e) {
                ui.post(() -> toast("上传失败：" + e.getMessage()));
            }
        });
    }

    private void toast(String msg) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show();
    }
}
