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
for _ in range(5):
    # A Wayland compositor hands the window its new size once a frame has been committed to it.
    for _ in range(20):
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


def run_in_a_window(installed_metadata, extra):
    """The output of the window script, run with this checkout's entry points on the path."""
    environment = {name: value for name, value in os.environ.items()
                   if name not in ('DISPLAY', 'WAYLAND_DISPLAY', 'OPENGLCONTEXT_BACKEND')}
    environment.update(
        OPENGLCONTEXT_VULKAN_ADAPTER='software', OPENGLCONTEXT_VULKAN_VALIDATION='1', OPENGLCONTEXT_HIDDEN='0',
        QT_QPA_PLATFORM='xcb', PYTHONPATH=os.pathsep.join([str(installed_metadata)] + sys.path))
    environment.update(extra)
    return subprocess.run(['xvfb-run', '-a', sys.executable, '-c', IN_A_WINDOW], capture_output=True, text=True,
                          timeout=300, env=environment, check=False)


def test_a_context_draws_into_a_qt_window(installed_metadata):
    if not translator_found():
        pytest.skip('no WGSL to SPIR-V translator (naga)')
    if not shutil.which('xvfb-run'):
        pytest.skip('no xvfb-run, and the window is not tried on the display of this session')
    reason = vulkan_unavailable(prefer='software')
    if reason:
        pytest.skip(reason)
    done = run_in_a_window(installed_metadata, {})
    assert done.stdout.strip().endswith('presented'), done.stderr[-3000:]
    assert done.returncode == 0, done.stderr[-3000:]
