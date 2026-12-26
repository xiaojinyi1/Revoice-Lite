using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Threading;
using System.Windows.Forms;

namespace RevoiceInstaller
{
    internal static class UiTheme
    {
        public static readonly Color Background = Color.FromArgb(247, 243, 237);
        public static readonly Color Card = Color.FromArgb(255, 253, 250);
        public static readonly Color Text = Color.FromArgb(33, 30, 26);
        public static readonly Color Muted = Color.FromArgb(116, 108, 98);
        public static readonly Color Accent = Color.FromArgb(232, 106, 51);
        public static readonly Color AccentDark = Color.FromArgb(183, 72, 29);
        public static readonly Color Soft = Color.FromArgb(253, 235, 221);
        public static readonly Color Border = Color.FromArgb(227, 218, 206);
        public static readonly Color Track = Color.FromArgb(231, 223, 212);
        public static readonly Color Error = Color.FromArgb(185, 65, 43);

        public static GraphicsPath Rounded(RectangleF bounds, float radius)
        {
            GraphicsPath path = new GraphicsPath();
            float diameter = Math.Min(radius * 2, Math.Min(bounds.Width, bounds.Height));
            if (diameter <= 0.1f)
            {
                path.AddRectangle(bounds);
                return path;
            }
            RectangleF arc = new RectangleF(bounds.X, bounds.Y, diameter, diameter);
            path.AddArc(arc, 180, 90);
            arc.X = bounds.Right - diameter;
            path.AddArc(arc, 270, 90);
            arc.Y = bounds.Bottom - diameter;
            path.AddArc(arc, 0, 90);
            arc.X = bounds.X;
            path.AddArc(arc, 90, 90);
            path.CloseFigure();
            return path;
        }

        public static Color Blend(Color a, Color b, double amount)
        {
            amount = Math.Max(0, Math.Min(1, amount));
            return Color.FromArgb(
                (int)(a.A + (b.A - a.A) * amount),
                (int)(a.R + (b.R - a.R) * amount),
                (int)(a.G + (b.G - a.G) * amount),
                (int)(a.B + (b.B - a.B) * amount));
        }
    }

    internal sealed class BrandMark : Control
    {
        public BrandMark()
        {
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw | ControlStyles.SupportsTransparentBackColor, true);
            BackColor = Color.Transparent;
            TabStop = false;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            float w = ClientSize.Width;
            float h = ClientSize.Height;
            RectangleF bounds = new RectangleF(0.5f, 0.5f, w - 1.5f, h - 1.5f);
            using (GraphicsPath shape = UiTheme.Rounded(bounds, w * 0.245f))
            using (LinearGradientBrush fill = new LinearGradientBrush(bounds, Color.FromArgb(243, 130, 75), Color.FromArgb(218, 88, 40), 48f))
            {
                g.FillPath(fill, shape);
            }
            float unit = w / 64f;
            float[] centers = new float[] { 16f, 24f, 32f, 40f, 48f };
            float[] heights = new float[] { 15f, 29f, 42f, 29f, 15f };
            using (SolidBrush brush = new SolidBrush(Color.FromArgb(255, 250, 242)))
            {
                for (int i = 0; i < centers.Length; i++)
                {
                    float bw = 5.4f * unit;
                    RectangleF bar = new RectangleF((centers[i] - 2.7f) * unit, (32f - heights[i] / 2f) * unit, bw, heights[i] * unit);
                    using (GraphicsPath rounded = UiTheme.Rounded(bar, bw / 2f)) g.FillPath(brush, rounded);
                }
            }
        }
    }

    internal sealed class CardPanel : Panel
    {
        public CardPanel()
        {
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer |
                ControlStyles.ResizeRedraw | ControlStyles.SupportsTransparentBackColor, true);
            BackColor = Color.Transparent;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            RectangleF bounds = new RectangleF(0.5f, 0.5f, Width - 1.5f, Height - 1.5f);
            using (GraphicsPath path = UiTheme.Rounded(bounds, 14f))
            using (SolidBrush fill = new SolidBrush(UiTheme.Card))
            using (Pen border = new Pen(UiTheme.Border, 1f))
            {
                e.Graphics.FillPath(fill, path);
                e.Graphics.DrawPath(border, path);
            }
        }
    }

    internal sealed class SmoothProgressBar : Control
    {
        private readonly System.Windows.Forms.Timer animation = new System.Windows.Forms.Timer();
        private double fraction;
        private bool indeterminate;
        private bool failed;

        public SmoothProgressBar()
        {
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer |
                ControlStyles.ResizeRedraw | ControlStyles.SupportsTransparentBackColor, true);
            BackColor = Color.Transparent;
            TabStop = false;
            animation.Interval = 33;
            animation.Tick += delegate { if (indeterminate) Invalidate(); };
        }

        public double Fraction
        {
            get { return fraction; }
            set { fraction = Math.Max(0, Math.Min(1, value)); Invalidate(); }
        }

        public bool Indeterminate
        {
            get { return indeterminate; }
            set
            {
                indeterminate = value;
                animation.Enabled = value && Visible;
                Invalidate();
            }
        }

        public bool Failed
        {
            get { return failed; }
            set { failed = value; Invalidate(); }
        }

        protected override void OnVisibleChanged(EventArgs e)
        {
            base.OnVisibleChanged(e);
            animation.Enabled = Visible && Indeterminate;
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing) animation.Dispose();
            base.Dispose(disposing);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            RectangleF track = new RectangleF(0, 0, Width, Height);
            using (GraphicsPath shape = UiTheme.Rounded(track, Height / 2f))
            using (SolidBrush background = new SolidBrush(UiTheme.Track))
            {
                g.FillPath(background, shape);
                Region oldClip = g.Clip;
                g.SetClip(shape);
                Color from = failed ? UiTheme.Error : UiTheme.Accent;
                Color to = failed ? Color.FromArgb(218, 96, 68) : Color.FromArgb(245, 148, 78);
                if (indeterminate)
                {
                    double phase = (Environment.TickCount % 1700) / 1700.0;
                    double eased = (1 - Math.Cos(phase * Math.PI * 2)) / 2;
                    float width = (float)(Width * 0.28);
                    float x = (float)((Width - width) * eased);
                    RectangleF segment = new RectangleF(x, 0, width, Height);
                    using (LinearGradientBrush brush = new LinearGradientBrush(new RectangleF(x - 1, 0, width + 2, Height), from, to, 0f))
                    {
                        g.FillRectangle(brush, segment);
                    }
                }
                else if (fraction > 0)
                {
                    RectangleF fill = new RectangleF(0, 0, (float)(Width * fraction), Height);
                    using (LinearGradientBrush brush = new LinearGradientBrush(new RectangleF(0, 0, Math.Max(2, Width), Height), from, to, 0f))
                    {
                        g.FillRectangle(brush, fill);
                    }
                }
                g.Clip = oldClip;
            }
        }
    }

    internal sealed class InstallerForm : Form
    {
        private readonly InstallerOptions options;
        private readonly string cacheDir;
        private readonly Panel welcomePanel;
        private readonly Panel progressPanel;
        private readonly Button actionButton;
        private readonly Button cancelButton;
        private readonly Button progressPrimary;
        private readonly Button progressSecondary;
        private readonly CheckBox launchCheck;
        private readonly Label headlineLabel;
        private readonly Label detailLabel;
        private readonly Label statsLabel;
        private readonly Label percentLabel;
        private readonly Label hintLabel;
        private readonly Label footerLabel;
        private readonly SmoothProgressBar progressBar;

        private Thread worker;
        private CancellationTokenSource cancellation;
        private InstallerEngine engine;
        private InstallResult lastResult;
        private volatile bool running;
        private bool pendingClose;
        private InstallStage currentStage = InstallStage.Preparing;

        public InstallerForm(InstallerOptions options, string cacheDir)
        {
            this.options = options;
            this.cacheDir = cacheDir;
            Text = "Revoice Lite 安装程序";
            ClientSize = new Size(700, 500);
            BackColor = UiTheme.Background;
            ForeColor = UiTheme.Text;
            Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Regular, GraphicsUnit.Point);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            ShowInTaskbar = true;
            AutoScaleMode = AutoScaleMode.None;
            DoubleBuffered = true;
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); }
            catch { }

            welcomePanel = new Panel();
            welcomePanel.Location = new Point(0, 0);
            welcomePanel.Size = ClientSize;
            welcomePanel.BackColor = UiTheme.Background;
            Controls.Add(welcomePanel);

            BrandMark welcomeMark = new BrandMark();
            welcomeMark.Location = new Point(42, 32);
            welcomeMark.Size = new Size(68, 68);
            welcomePanel.Controls.Add(welcomeMark);

            Label product = MakeLabel("Revoice Lite", 23f, FontStyle.Bold, UiTheme.Text);
            product.Location = new Point(128, 31);
            product.AutoSize = true;
            welcomePanel.Controls.Add(product);
            Label productSub = MakeLabel("本地视频配音工作台 · 独立桌面端", 9.5f, FontStyle.Regular, UiTheme.Muted);
            productSub.Location = new Point(131, 75);
            productSub.AutoSize = true;
            welcomePanel.Controls.Add(productSub);

            Label pill = MakeLabel(BuildManifest.Offline ? "离线完整包" : "在线安装", 8.5f, FontStyle.Bold, UiTheme.AccentDark);
            pill.BackColor = UiTheme.Soft;
            pill.AutoSize = true;
            pill.Padding = new Padding(11, 5, 11, 5);
            pill.Location = new Point(614, 43);
            welcomePanel.Controls.Add(pill);

            Panel accent = new Panel();
            accent.BackColor = UiTheme.Accent;
            accent.Location = new Point(42, 126);
            accent.Size = new Size(34, 3);
            welcomePanel.Controls.Add(accent);

            Label headline = MakeLabel(BuildManifest.Offline ? "安装完整桌面端，无需再下载资源" : "把完整工作台装到这台电脑", 18f, FontStyle.Bold, UiTheme.Text);
            headline.Location = new Point(42, 143);
            headline.AutoSize = true;
            welcomePanel.Controls.Add(headline);

            string intro = BuildManifest.Offline
                ? "此安装程序已内置 Revoice Lite 0.3.0、全部本地 AI 模型和运行环境。双击一次即可完成安装，整个过程不需要联网。"
                : "一键下载并安装 Revoice Lite 0.3.0 完整桌面端，包含本地转写、语音克隆、配音和质检所需的全部模型与运行环境。";
            Label introduction = MakeLabel(intro, 10f, FontStyle.Regular, UiTheme.Muted);
            introduction.Location = new Point(42, 190);
            introduction.Size = new Size(616, 56);
            welcomePanel.Controls.Add(introduction);

            CardPanel card = new CardPanel();
            card.Location = new Point(42, 260);
            card.Size = new Size(616, 138);
            welcomePanel.Controls.Add(card);
            string installPath = String.IsNullOrWhiteSpace(options.InstallDir)
                ? "%LOCALAPPDATA%\\Programs\\Revoice Lite"
                : options.InstallDir;
            AddInfoRow(card, 14, BuildManifest.Offline ? "内置资源" : "下载大小", "约 4.64 GB · 完整本地 AI 模型、依赖与运行环境");
            AddInfoRow(card, 44, "安装之后", "约 5.9 GB · 独立桌面端，无需 Docker、Python 或联网使用");
            AddInfoRow(card, 74, "安装位置", installPath);
            AddInfoRow(card, 104, BuildManifest.Offline ? "运行方式" : "系统要求", BuildManifest.Offline ? "完全离线安装 · 至少 12 GB 可用磁盘空间" : "Windows 10 / 11 x64 · 至少 12 GB 可用磁盘空间");

            launchCheck = new CheckBox();
            launchCheck.Text = "安装完成后启动 Revoice Lite";
            launchCheck.ForeColor = UiTheme.Text;
            launchCheck.Font = new Font("Microsoft YaHei UI", 9.5f);
            launchCheck.AutoSize = true;
            launchCheck.Checked = true;
            launchCheck.Location = new Point(42, 414);
            launchCheck.Cursor = Cursors.Hand;
            welcomePanel.Controls.Add(launchCheck);

            actionButton = MakePrimaryButton("立即安装", new Point(498, 428), new Size(160, 42));
            actionButton.Click += delegate { StartInstall(); };
            welcomePanel.Controls.Add(actionButton);
            cancelButton = MakeSecondaryButton("取消", new Point(386, 428), new Size(100, 42));
            cancelButton.Click += delegate { Close(); };
            welcomePanel.Controls.Add(cancelButton);

            Label welcomeFooter = MakeLabel(BuildManifest.Offline ? "单文件离线完整包 · 无需网络" : "从 GitHub Releases 下载 · 逐文件 SHA-256 校验", 8.5f, FontStyle.Regular, UiTheme.Muted);
            welcomeFooter.Location = new Point(42, 442);
            welcomeFooter.AutoSize = true;
            welcomeFooter.BackColor = UiTheme.Background;
            welcomePanel.Controls.Add(welcomeFooter);

            progressPanel = new Panel();
            progressPanel.Location = new Point(0, 0);
            progressPanel.Size = ClientSize;
            progressPanel.BackColor = UiTheme.Background;
            progressPanel.Visible = false;
            Controls.Add(progressPanel);

            BrandMark smallMark = new BrandMark();
            smallMark.Location = new Point(42, 29);
            smallMark.Size = new Size(54, 54);
            progressPanel.Controls.Add(smallMark);
            Label progressTitle = MakeLabel("Revoice Lite 安装程序", 15.5f, FontStyle.Bold, UiTheme.Text);
            progressTitle.Location = new Point(112, 30);
            progressTitle.AutoSize = true;
            progressPanel.Controls.Add(progressTitle);
            Label progressSub = MakeLabel("本地视频配音工作台 · " + (BuildManifest.Offline ? "离线完整安装" : "在线完整安装"), 9f, FontStyle.Regular, UiTheme.Muted);
            progressSub.Location = new Point(114, 60);
            progressSub.AutoSize = true;
            progressPanel.Controls.Add(progressSub);

            headlineLabel = MakeLabel("准备安装", 20f, FontStyle.Bold, UiTheme.Text);
            headlineLabel.Location = new Point(42, 121);
            headlineLabel.AutoSize = true;
            progressPanel.Controls.Add(headlineLabel);

            detailLabel = MakeLabel("", 10f, FontStyle.Regular, UiTheme.Muted);
            detailLabel.Location = new Point(42, 169);
            detailLabel.Size = new Size(616, 54);
            progressPanel.Controls.Add(detailLabel);

            progressBar = new SmoothProgressBar();
            progressBar.Location = new Point(42, 242);
            progressBar.Size = new Size(616, 14);
            progressPanel.Controls.Add(progressBar);

            statsLabel = MakeLabel("", 9.5f, FontStyle.Regular, UiTheme.Muted);
            statsLabel.Location = new Point(42, 273);
            statsLabel.Size = new Size(506, 26);
            statsLabel.AutoEllipsis = true;
            progressPanel.Controls.Add(statsLabel);

            percentLabel = MakeLabel("0%", 15f, FontStyle.Bold, UiTheme.Text);
            percentLabel.Location = new Point(566, 267);
            percentLabel.Size = new Size(92, 32);
            percentLabel.TextAlign = ContentAlignment.MiddleRight;
            progressPanel.Controls.Add(percentLabel);

            hintLabel = MakeLabel("", 9f, FontStyle.Regular, UiTheme.Muted);
            hintLabel.Location = new Point(42, 318);
            hintLabel.Size = new Size(616, 66);
            progressPanel.Controls.Add(hintLabel);

            progressPrimary = MakePrimaryButton("重试", new Point(498, 428), new Size(160, 42));
            progressPrimary.Visible = false;
            progressPrimary.Click += delegate
            {
                if (currentStage == InstallStage.Completed)
                {
                    if (lastResult != null && LaunchInstalled(lastResult)) Close();
                }
                else if (currentStage == InstallStage.Failed)
                {
                    StartInstall();
                }
            };
            progressPanel.Controls.Add(progressPrimary);
            progressSecondary = MakeSecondaryButton("取消下载", new Point(386, 428), new Size(100, 42));
            progressSecondary.Click += delegate { HandleProgressSecondary(); };
            progressPanel.Controls.Add(progressSecondary);

            footerLabel = MakeLabel((BuildManifest.Offline ? "离线完整包" : "在线安装器") + " · v" + BuildManifest.Version + " · Windows x64", 8.5f, FontStyle.Regular, UiTheme.Muted);
            footerLabel.Location = new Point(42, 442);
            footerLabel.AutoSize = true;
            progressPanel.Controls.Add(footerLabel);
        }

        private static Label MakeLabel(string text, float size, FontStyle style, Color color)
        {
            Label label = new Label();
            label.Text = text;
            label.Font = new Font("Microsoft YaHei UI", size, style);
            label.ForeColor = color;
            label.BackColor = Color.Transparent;
            label.AutoEllipsis = false;
            return label;
        }

        private void AddInfoRow(CardPanel card, int y, string title, string value)
        {
            Label left = MakeLabel(title, 8.8f, FontStyle.Regular, UiTheme.Muted);
            left.Location = new Point(20, y);
            left.Size = new Size(88, 22);
            left.BackColor = UiTheme.Card;
            card.Controls.Add(left);
            Label right = MakeLabel(value, 9.2f, FontStyle.Regular, UiTheme.Text);
            right.Location = new Point(112, y);
            right.Size = new Size(484, 23);
            right.BackColor = UiTheme.Card;
            right.AutoEllipsis = true;
            card.Controls.Add(right);
        }

        private Button MakePrimaryButton(string text, Point location, Size size)
        {
            Button button = new Button();
            button.Text = text;
            button.Location = location;
            button.Size = size;
            button.FlatStyle = FlatStyle.Flat;
            button.FlatAppearance.BorderSize = 0;
            button.BackColor = UiTheme.Text;
            button.ForeColor = Color.FromArgb(255, 250, 243);
            button.Font = new Font("Microsoft YaHei UI", 10f, FontStyle.Bold);
            button.Cursor = Cursors.Hand;
            button.UseVisualStyleBackColor = false;
            button.TabStop = true;
            button.MouseEnter += delegate { if (button.Enabled) button.BackColor = Color.FromArgb(59, 51, 43); };
            button.MouseLeave += delegate { button.BackColor = UiTheme.Text; };
            return button;
        }

        private Button MakeSecondaryButton(string text, Point location, Size size)
        {
            Button button = new Button();
            button.Text = text;
            button.Location = location;
            button.Size = size;
            button.FlatStyle = FlatStyle.Flat;
            button.FlatAppearance.BorderColor = UiTheme.Border;
            button.FlatAppearance.BorderSize = 1;
            button.BackColor = Color.FromArgb(255, 252, 247);
            button.ForeColor = UiTheme.Text;
            button.Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Regular);
            button.Cursor = Cursors.Hand;
            button.UseVisualStyleBackColor = false;
            button.MouseEnter += delegate { if (button.Enabled) button.BackColor = Color.FromArgb(248, 239, 229); };
            button.MouseLeave += delegate { button.BackColor = Color.FromArgb(255, 252, 247); };
            return button;
        }

        private void StartInstall()
        {
            if (running) return;
            running = true;
            pendingClose = false;
            lastResult = null;
            currentStage = InstallStage.Preparing;
            if (cancellation != null) { try { cancellation.Dispose(); } catch { } }
            cancellation = new CancellationTokenSource();
            welcomePanel.Visible = false;
            progressPanel.Visible = true;
            progressPanel.BringToFront();
            progressPrimary.Visible = false;
            progressSecondary.Text = "取消下载";
            progressSecondary.Enabled = true;
            progressBar.Failed = false;
            progressBar.Fraction = 0;
            progressBar.Indeterminate = true;
            headlineLabel.Text = "正在准备安装";
            detailLabel.Text = BuildManifest.Offline ? "正在准备解压内置完整资源…" : "正在连接发布地址，准备下载完整资源…";
            statsLabel.Text = "";
            percentLabel.Text = "…";
            hintLabel.Text = BuildManifest.Offline ? "安装包已包含全部资源，无需网络连接。" : "下载进度将自动保存；如果网络中断，再次运行即可断点续传。";
            engine = new InstallerEngine(options, cacheDir, cancellation.Token, OnEngineProgress);
            worker = new Thread(new ThreadStart(RunWorker));
            worker.IsBackground = true;
            worker.Name = "RevoiceLiteInstallerWorker";
            worker.Start();
        }

        private void RunWorker()
        {
            InstallResult result;
            try { result = engine.Run(); }
            catch (Exception error)
            {
                result = new InstallResult { Success = false, ExitCode = 1, Error = error.Message };
            }
            lastResult = result;
            try
            {
                if (!IsDisposed && IsHandleCreated) BeginInvoke(new Action<InstallResult>(OnWorkerFinished), result);
            }
            catch { }
        }

        private void OnEngineProgress(ProgressInfo info)
        {
            try
            {
                if (!IsDisposed && IsHandleCreated) BeginInvoke(new Action<ProgressInfo>(ApplyProgress), info);
            }
            catch { }
        }

        private void ApplyProgress(ProgressInfo info)
        {
            if (IsDisposed || !running || lastResult != null) return;
            currentStage = info.Stage;
            if (!String.IsNullOrEmpty(info.Headline)) headlineLabel.Text = info.Headline;
            if (info.Detail != null) detailLabel.Text = info.Detail;
            if (info.Stats != null) statsLabel.Text = info.Stats;
            if (info.Hint != null) hintLabel.Text = info.Hint;
            detailLabel.ForeColor = UiTheme.Muted;
            statsLabel.ForeColor = UiTheme.Muted;
            hintLabel.ForeColor = UiTheme.Muted;
            progressBar.Failed = false;
            if (info.Indeterminate)
            {
                progressBar.Indeterminate = true;
                percentLabel.Text = "…";
            }
            else
            {
                progressBar.Indeterminate = false;
                progressBar.Fraction = info.Fraction;
                percentLabel.Text = ((int)Math.Floor(info.Fraction * 100 + 0.0001)).ToString() + "%";
            }
            if (info.Stage == InstallStage.Installing)
            {
                progressPrimary.Visible = false;
                progressSecondary.Enabled = false;
                progressSecondary.Text = "正在安装";
                progressBar.Indeterminate = true;
                percentLabel.Text = "…";
            }
            else if (info.Stage == InstallStage.Completed) { }
        }

        private void OnWorkerFinished(InstallResult result)
        {
            running = false;
            lastResult = result;
            if (result.Success)
            {
                ShowCompleted(result);
                if (launchCheck.Checked && !options.NoLaunch)
                {
                    BeginInvoke(new Action(delegate
                    {
                        if (LaunchInstalled(result)) Close();
                    }));
                }
                return;
            }
            if (result.Cancelled)
            {
                if (pendingClose) { Close(); return; }
                progressPanel.Visible = false;
                welcomePanel.Visible = true;
                actionButton.Text = "继续安装";
                return;
            }
            ShowFailed(result);
            if (pendingClose) Close();
        }

        private void ShowCompleted(InstallResult result)
        {
            currentStage = InstallStage.Completed;
            headlineLabel.Text = "安装完成";
            headlineLabel.ForeColor = UiTheme.Text;
            detailLabel.ForeColor = UiTheme.Muted;
            detailLabel.Text = "Revoice Lite 0.3.0 已安装完成，完整本地 AI 资源已就绪。现在可以开始使用。";
            statsLabel.ForeColor = UiTheme.Text;
            statsLabel.Text = "已安装到 " + result.InstalledExe;
            hintLabel.ForeColor = UiTheme.Muted;
            hintLabel.Text = "桌面与开始菜单快捷方式已创建。以后无需运行安装程序，直接打开 Revoice Lite 即可。";
            progressBar.Indeterminate = false;
            progressBar.Failed = false;
            progressBar.Fraction = 1.0;
            percentLabel.Visible = false;
            statsLabel.Width = 616;
            progressPrimary.Text = "启动 Revoice Lite";
            progressPrimary.Visible = true;
            progressPrimary.Enabled = true;
            progressPrimary.BackColor = UiTheme.Text;
            progressSecondary.Text = "关闭";
            progressSecondary.Enabled = true;
        }

        private void ShowFailed(InstallResult result)
        {
            currentStage = InstallStage.Failed;
            progressBar.Indeterminate = false;
            progressBar.Failed = true;
            progressBar.Fraction = Math.Max(0.04, progressBar.Fraction);
            percentLabel.Visible = true;
            percentLabel.Text = "!";
            percentLabel.ForeColor = UiTheme.Error;
            statsLabel.Width = 506;
            statsLabel.ForeColor = UiTheme.Error;
            statsLabel.Text = "安装未完成 · 进度已保留";
            headlineLabel.Text = "需要处理一下才能继续";
            headlineLabel.ForeColor = UiTheme.Text;
            detailLabel.ForeColor = UiTheme.Error;
            detailLabel.Text = result.Error ?? "安装过程中发生未知错误，请重试。";
            hintLabel.ForeColor = UiTheme.Muted;
            hintLabel.Text = "可以修正问题后点击“重试”，已下载或解压的内容会被复用。\r\n日志：" + (result.LogPath ?? Path.Combine(cacheDir, "installer.log"));
            progressPrimary.Text = "重试";
            progressPrimary.Visible = true;
            progressPrimary.Enabled = true;
            progressPrimary.BackColor = UiTheme.Text;
            progressSecondary.Text = "关闭";
            progressSecondary.Enabled = true;
        }

        private void HandleProgressSecondary()
        {
            if (running)
            {
                if (engine != null && engine.IsInstalling) return;
                try { cancellation.Cancel(); } catch { }
                progressSecondary.Enabled = false;
                progressSecondary.Text = "正在取消…";
                hintLabel.ForeColor = UiTheme.Muted;
                hintLabel.Text = "正在安全停止当前操作。已下载的进度会保留，下次点击“继续安装”即可恢复。";
                return;
            }
            Close();
        }

        private bool LaunchInstalled(InstallResult result)
        {
            try
            {
                if (result == null || String.IsNullOrEmpty(result.InstalledExe) || !File.Exists(result.InstalledExe))
                {
                    throw new FileNotFoundException("找不到已安装的 Revoice Lite 主程序。", result == null ? String.Empty : result.InstalledExe);
                }
                ProcessStartInfo start = new ProcessStartInfo(result.InstalledExe, "--no-sandbox");
                start.UseShellExecute = true;
                start.WorkingDirectory = Path.GetDirectoryName(result.InstalledExe);
                Process.Start(start);
                return true;
            }
            catch (Exception error)
            {
                MessageBox.Show(this, "Revoice Lite 已安装，但暂时无法自动启动：\r\n\r\n" + error.Message + "\r\n\r\n请从开始菜单或桌面快捷方式打开。",
                    "Revoice Lite", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return false;
            }
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (running)
            {
                if ((engine != null && engine.IsInstalling) || currentStage == InstallStage.Installing)
                {
                    e.Cancel = true;
                    MessageBox.Show(this, "正在安装程序文件，此时不能关闭窗口。\r\n请稍候，通常只需 1–3 分钟。", "Revoice Lite 安装程序", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    base.OnFormClosing(e);
                    return;
                }
                DialogResult answer = MessageBox.Show(this, "当前操作尚未完成。已下载或解压的进度会保留，下次可以继续。\r\n\r\n确定取消并退出吗？",
                    "Revoice Lite 安装程序", MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2);
                if (answer != DialogResult.Yes)
                {
                    e.Cancel = true;
                }
                else
                {
                    pendingClose = true;
                    try { cancellation.Cancel(); } catch { }
                    progressSecondary.Text = "正在取消…";
                    progressSecondary.Enabled = false;
                    e.Cancel = true;
                }
            }
            base.OnFormClosing(e);
        }
    }
}
