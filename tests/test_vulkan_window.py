"""The ``vulkan-qt`` window system: frames of an ``api='vulkan'`` context presented to a QWindow's swapchain

Each case runs in a child process on a virtual X server of its own (``xvfb-run``) or, where
``OPENGLCONTEXT_REAL_WINDOW=1`` and a Wayland session are present, on that session's compositor, and never
on the display of the session running the tests.  The driver is lavapipe.
"""
import os
import shutil
import subprocess
import sys

import pytest

pytest.importorskip('OpenGLContext.windowsystem.presented', reason='the engine has no Vulkan window systems')

from OpenGLContext.backends.vulkan.shaders import translator_found
from OpenGLContext.testing.glcontext import vulkan_unavailable

from OpenGLContext_qt.vulkanwindow import PLATFORMS, surface_info


class Application:
    """A stand-in for the QGuiApplication whose native interface answers a display."""

    def __init__(self, connection):
        self.connection = connection

    def nativeInterface(self):
        return self

    def display(self):
        return self.connection


def test_an_xcb_window_is_an_x_window_on_the_x_display():
    application = Application(0x1000)
    assert surface_info('xcb', 77, application) == {'platform': 'x11', 'window': 77, 'display': 0x1000}


def test_a_wayland_window_is_its_wl_surface_on_the_wl_display():
    application = Application(0x2000)
    assert surface_info('wayland', 0x3000, application) == {'platform': 'wayland', 'window': 0x3000, 'display': 0x2000}


def test_a_windows_window_needs_no_display():
    assert surface_info('windows', 5, Application(0)) == {'platform': 'windows', 'window': 5}


@pytest.mark.parametrize('plugin', ['cocoa', 'offscreen', 'eglfs', 'minimal'])
def test_a_platform_plugin_with_no_vulkan_surface_is_named(plugin):
    with pytest.raises(RuntimeError, match=plugin) as raised:
        surface_info(plugin, 1, Application(0))
    assert all(name in str(raised.value) for name in PLATFORMS)


IN_A_WINDOW = """
from OpenGLContext import windowsystem
from OpenGLContext.scenegraph.basenodes import Appearance, Box, Material, Shape, Viewpoint, sceneGraph
from OpenGLContext_qt.qtcontext import QtContext
context = QtContext(api='vulkan', size=(64, 48))
system = context.windowsystem
assert system.name == 'vulkan-qt', system.name
assert system.window is not None
context.sg = sceneGraph(children=[
    Viewpoint(position=(0.0, 0.0, 5.0)),
    Shape(geometry=Box(), appearance=Appearance(material=Material(diffuseColor=(1.0, 0.0, 0.0))))])
for _ in range(5):
    context.OnDraw(force=1)
    system.swap()
red, green, blue = system.readFrame()[24, 32]
assert red > 100 and green < 50, (red, green, blue)
assert system.presenter.presented >= 5, system.presenter.presented
from PySide6 import QtGui
system.window.resize(80, 60)
for _ in range(200):
    # A Wayland compositor hands the window its new size once a frame has been committed to it.
    QtGui.QGuiApplication.instance().processEvents()
    context.OnDraw(force=1)
    system.swap()
# The size the compositor gave the window, which a Wayland compositor may choose for itself.
ratio = system.window.devicePixelRatio()
wanted = (system.window.width() * ratio, system.window.height() * ratio)
assert all(abs(got - want) <= 1 for got, want in zip(system.size, wanted)), (system.size, wanted)
assert system.presenter.size == system.size, (system.presenter.size, system.size)
messages = system.device.messages
assert not messages, messages[:3]
print('presented', flush=True)
context.OnQuit()
"""


LOOP = """
from PySide6 import QtCore, QtGui
from OpenGLContext.scenegraph.basenodes import Appearance, Box, Material, Shape, Viewpoint, sceneGraph
from OpenGLContext_qt.qtcontext import QtContext
context = QtContext(api='vulkan', size=(120, 90))
system = context.windowsystem
context.sg = sceneGraph(children=[
    Viewpoint(position=(0.0, 0.0, 5.0)),
    Shape(geometry=Box(), appearance=Appearance(material=Material(diffuseColor=(1.0, 0.0, 0.0))))])
"""

#: The window is resized while Qt's own loop draws it, as a user dragging an edge does.
RESIZED_IN_THE_LOOP = LOOP + """
steps = [(160, 100), (90, 70), (200, 150), (60, 40)]
rows = []

def settle(left=40):
    # The platform answers a resize with a frame or two; the loop draws them as the timer fires.
    ratio = system.window.devicePixelRatio()
    want = (system.window.width() * ratio, system.window.height() * ratio)
    done = all(abs(got - need) <= 1 for got, need in zip(system.size, want)) and system.presenter.size == system.size
    if done or not left:
        rows.append((system.size, system.readFrame().shape[:2], len(system.device.messages)))
        step()
    else:
        QtCore.QTimer.singleShot(100, lambda: settle(left - 1))

def step():
    if steps:
        system.window.resize(*steps.pop(0))
        QtCore.QTimer.singleShot(100, settle)
    else:
        for size, frame, messages in rows:
            assert (frame[1], frame[0]) == size, (frame, size)
            assert not messages, messages
        assert len({size for size, _, _ in rows}) == len(rows), rows
        print('resized', flush=True)
        context.OnQuit()

QtCore.QTimer.singleShot(500, step)
system.mainLoop()
"""

#: The window is placed in a layout, which makes it a child of another window, and the host is resized.
EMBEDDED_IN_A_CONTAINER = LOOP.replace("from PySide6 import QtCore, QtGui", "from PySide6 import QtCore, QtGui, QtWidgets\napplication = QtWidgets.QApplication([])") + """
host = QtWidgets.QMainWindow()
host.setCentralWidget(system.container(host))
host.resize(300, 200)
host.show()
steps = [(400, 260), (250, 180)]

def settle(left=60):
    ratio = system.window.devicePixelRatio()
    want = (system.window.width() * ratio, system.window.height() * ratio)
    done = (system.presenter is not None and all(abs(got - need) <= 1 for got, need in zip(system.size, want))
            and system.presenter.size == system.size and system.window.width() > 120)
    if done or not left:
        assert done, (system.size, want, system.presenter)
        assert not system.device.messages, system.device.messages[:3]
        step()
    else:
        QtCore.QTimer.singleShot(100, lambda: settle(left - 1))

def step():
    if steps:
        host.resize(*steps.pop(0))
        QtCore.QTimer.singleShot(100, settle)
    else:
        print('embedded', flush=True)
        context.OnQuit()
        application.quit()

QtCore.QTimer.singleShot(500, settle)
system.mainLoop()
"""


def run_in_a_window(installed_metadata, script, platform):
    """The completed process of ``script`` run on a virtual X server, or on the session's Wayland compositor.

    This checkout's entry points are on the path.  Wayland is the real session's, asked for with
    ``OPENGLCONTEXT_REAL_WINDOW=1``.
    """
    environment = {name: value for name, value in os.environ.items()
                   if name not in ('DISPLAY', 'WAYLAND_DISPLAY', 'OPENGLCONTEXT_BACKEND')}
    environment.update(
        OPENGLCONTEXT_VULKAN_ADAPTER='software', OPENGLCONTEXT_VULKAN_VALIDATION='1', OPENGLCONTEXT_HIDDEN='0',
        QT_QPA_PLATFORM=platform, PYTHONPATH=os.pathsep.join([str(installed_metadata)] + sys.path))
    if platform == 'wayland':
        environment['WAYLAND_DISPLAY'] = os.environ['WAYLAND_DISPLAY']
        command = [sys.executable, '-c', script]
    else:
        command = ['xvfb-run', '-a', sys.executable, '-c', script]
    return subprocess.run(command, capture_output=True, text=True, timeout=300, env=environment, check=False)


@pytest.fixture(params=['xcb', 'wayland'])
def platform(request):
    """The Qt platform plugin a window is tried on, or a skip where this machine has no place to try it."""
    if not translator_found():
        pytest.skip('no WGSL to SPIR-V translator (naga)')
    reason = vulkan_unavailable(prefer='software')
    if reason:
        pytest.skip(reason)
    if request.param == 'xcb':
        if not shutil.which('xvfb-run'):
            pytest.skip('no xvfb-run, and the window is not tried on the display of this session')
    elif os.environ.get('OPENGLCONTEXT_REAL_WINDOW') != '1' or not os.environ.get('WAYLAND_DISPLAY'):
        pytest.skip('a window on the session\'s Wayland compositor is asked for with OPENGLCONTEXT_REAL_WINDOW=1')
    return request.param


@pytest.mark.parametrize(('script', 'ending'), [
    (IN_A_WINDOW, 'presented'), (RESIZED_IN_THE_LOOP, 'resized'), (EMBEDDED_IN_A_CONTAINER, 'embedded'),
], ids=['draws', 'resizes-in-the-loop', 'embeds-in-a-container'])
def test_a_context_in_a_qt_window(installed_metadata, platform, script, ending):
    done = run_in_a_window(installed_metadata, script, platform)
    assert done.stdout.strip().endswith(ending), done.stderr[-3000:]
    assert done.returncode == 0, done.stderr[-3000:]
