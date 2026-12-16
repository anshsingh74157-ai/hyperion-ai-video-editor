[app]
title = AI Video Editor
project_dir = .
project_file = ai_video_editor.pyproject
input_file = app.py
exec_directory = release/portable
icon = packaging/app_icon.ico

[python]
python_path = .build_venv/Scripts/python.exe
packages = Nuitka==4.1.1,ordered-set==4.1.0,zstandard==0.25.0

[qt]
qml_files = 
excluded_qml_plugins = QtQuick,QtQuick3D,QtCharts,QtWebEngine,QtTest,QtSensors
modules = Core,Gui,Multimedia,Widgets
plugins = iconengines,imageformats,multimedia,networkinformation,platforms,styles,tls

[nuitka]
macos.permissions = 
mode = standalone
extra_args = --mingw64 --assume-yes-for-downloads --jobs=4 --low-memory --lto=no --windows-console-mode=disable --noinclude-qt-translations --output-filename="AI Video Editor.exe" --noinclude-dlls=*Qt6WebEngine* --noinclude-dlls=*Qt6Pdf* --noinclude-dlls=*Qt6Quick* --noinclude-dlls=*Qt6Qml* --include-package=core --include-package=config --include-package=ui --noinclude-custom-mode=google.genai:bytecode --include-package-data=faster_whisper --include-package-data=certifi --nofollow-import-to=tests --nofollow-import-to=pytest --nofollow-import-to=unittest --nofollow-import-to=tkinter --nofollow-import-to=IPython --nofollow-import-to=matplotlib --nofollow-import-to=scipy --nofollow-import-to=torch --nofollow-import-to=pandas --nofollow-import-to=PySide6.QtWebEngineCore --nofollow-import-to=PySide6.QtWebEngineWidgets --nofollow-import-to=PySide6.QtPdf --nofollow-import-to=PySide6.QtQuick --nofollow-import-to=PySide6.QtQml

