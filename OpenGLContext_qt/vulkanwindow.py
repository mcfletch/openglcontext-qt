"""Vulkan in a Qt window: the frames of an ``api='vulkan'`` context presented to a QWindow's swapchain

Registered with OpenGLContext as the ``vulkan-qt`` window system.  A definition asks for it with
``Context(api='vulkan', windowsystem='qt')``, which the engine opens as ``vulkan-qt``, or
``QtContext(api='vulkan')``.

The window is the :class:`~OpenGLContext_qt.windowsystem.QtWindow` of the GL window system with the
Vulkan surface type and no ``QOpenGLContext``: its events, pointer and keyboard handling,
full-screen switch and container are those of
:class:`~OpenGLContext_qt.windowsystem.QtWindowSystem`.  What is drawn goes into the colour and depth
targets of a Vulkan device, and the swap copies the colour target into a swapchain on the window
(:class:`~OpenGLContext.windowsystem.presented.PresentedTargets`).  ``windowsystem.readFrame()`` reads
the colour target back.

The window's native handles make the surface (:meth:`QtVulkanWindowSystem.presentInfo`):

``xcb``
    ``winId()`` is the X window and ``QX11Application.display()`` the ``Display*``.
``wayland``
    ``winId()`` is the ``wl_surface`` (Qt 6.9 and later) and ``QWaylandApplication.display()`` the
    ``wl_display``.
``windows``
    ``winId()`` is the ``HWND``.

Other platform plugins (``cocoa``, ``offscreen``, ``eglfs``) make no surface here, and ``open`` raises
``RuntimeError`` naming the plugin.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, ClassVar

from OpenGLContext.backends.vulkan.device import VulkanDevice
from OpenGLContext.backends.vulkan.surface import VulkanSurface
from OpenGLContext.windowsystem.presented import PresentedTargets
from OpenGLContext.windowsystem.vulkan import VulkanWindowSystem
from PySide6 import QtGui

from OpenGLContext_qt.windowsystem import (
    QtWindow, QtWindowSystem, ensureApplication, hiddenRequested, platformName,
)

if TYPE_CHECKING:
    from OpenGLContext.contextdefinition import ContextDefinition

log = logging.getLogger(__name__)

__all__ = ['QtVulkanWindowSystem', 'surface_info']

#: The ``QGuiApplication.platformName()`` values a Vulkan surface is made on, and the engine's name for each.
PLATFORMS = {'xcb': 'x11', 'wayland': 'wayland', 'windows': 'windows'}


def surface_info(platform_name: str, winId: int, application: Any) -> dict[str, Any]:
    """What ``VulkanSurface`` needs to make a surface on a window: ``platform``, ``window`` and ``display``.

    platform_name - ``QGuiApplication.platformName()``
    winId - ``QWindow.winId()``
    application - the ``QGuiApplication``, whose native interface gives the display connection

    Raises ``RuntimeError`` for a platform plugin that has no Vulkan surface here.
    """
    platform = PLATFORMS.get(platform_name)
    if platform is None:
        raise RuntimeError(
            'the %r Qt platform plugin makes no Vulkan surface; it is made on %s'
            % (platform_name, ', '.join(sorted(PLATFORMS))))
    info: dict[str, Any] = {'platform': platform, 'window': int(winId)}
    if platform in ('x11', 'wayland'):
        # QX11Application and QWaylandApplication each answer display() with their connection.
        info['display'] = int(application.nativeInterface().display())
    return info


def make_surface(device: Any, info: dict[str, Any], canvas: Any) -> VulkanSurface:  # noqa: ARG001 the signature every surface factory has; only WebGPU uses a canvas
    """The swapchain surface of a window."""
    return VulkanSurface(device, info)


class QtVulkanWindowSystem(PresentedTargets, QtWindowSystem):
    """A QWindow that Vulkan frames are presented into."""

    name = 'vulkan-qt'
    apis = frozenset(['vulkan'])
    title = 'Vulkan'
    drawsWithGL: ClassVar[bool] = False
    colorUsage = VulkanWindowSystem.colorUsage

    surfaceFactory: ClassVar[Any] = staticmethod(make_surface)

    # -- lifetime ----------------------------------------------------------

    def open(self, definition: ContextDefinition, parent: Any = None) -> bool:
        _application, self.ownsApplication = ensureApplication()
        self.definition = definition
        window = self.window = QtWindow(self, parent)
        window.setSurfaceType(QtGui.QSurface.SurfaceType.VulkanSurface)
        window.setTitle(definition.title or self.context.getApplicationName())
        window.resize(*[int(value) for value in definition.size])
        window.create()
        if hiddenRequested():
            log.warning(
                'OPENGLCONTEXT_HIDDEN is not supported by the Qt window system, which needs a mapped '
                'window to present to; use the vulkan window system for headless capture. A window will open.')
        try:
            self.makeDevice('')
            window.show()
            if not self.waitForExposure():
                return False
            self.makeTargets(*self.windowSize())
            self.bindDevice()
        except BaseException:
            self.abandon()
            raise
        return True

    def makeDevice(self, adapterChoice: str) -> None:
        # OPENGLCONTEXT_VULKAN_ADAPTER names the device; the definition's adapter field is WebGPU's.
        self.adapterChoice = adapterChoice
        self.device = VulkanDevice.create(surface=True)

    def presentInfo(self) -> dict[str, Any]:
        window = self.window
        assert window is not None, 'the window has been released'
        return surface_info(platformName(), int(window.winId()), QtGui.QGuiApplication.instance())

    def windowSize(self) -> tuple[int, int]:
        """The window's size in the physical pixels the swapchain is measured in."""
        return QtWindowSystem.drawableSize(self)

    def drawableSize(self) -> tuple[int, int]:
        """The extent the surface was granted where the platform fixes one, else the window's size in physical pixels."""
        return self.presentedSize() or self.windowSize()

    def release(self) -> None:
        """Let the swapchain, the device and the targets go, and hold the window until :meth:`quit` closes it.

        The swapchain goes while the window it presents to is whole.
        """
        self.stopRenderTimer()
        self.closePresenter()
        self.closeDevice()
        self.closing, self.window = self.window, None

    def abandon(self) -> None:
        """Give back the presenter, the device and the window, wherever construction or use had got to."""
        self.stopRenderTimer()
        self.closePresenter()
        self.closeDevice()
        window, self.window = self.window, None
        if window is not None:
            window.destroy()

    def container(self, parent: Any = None) -> Any:
        """Wrap the window in a QWidget for a layout, with the swapchain made again once the container shows it.

        Placing a window in a container changes what the window's surface is to the platform (a Wayland
        ``wl_surface`` becomes a subsurface, an X window gets a new parent), and a swapchain made before
        that does not survive it.
        """
        self.closePresenter()
        return super().container(parent)

    def onPlatformSurface(self, kind: Any) -> None:
        """Give the swapchain up before the native window goes; :meth:`onExpose` makes one on the new window.

        Qt makes the native window again when the window is given a new parent, and the surface was made from
        the old one's handles.
        """
        if kind == QtGui.QPlatformSurfaceEvent.SurfaceEventType.SurfaceAboutToBeDestroyed:
            self.closePresenter()

    def ensurePresenter(self) -> None:
        """Make the swapchain on the window's current native window where there is none."""
        if self.presenter is None and self.device is not None and self.window is not None and self.window.isExposed():
            self.bindDevice()
            self.context.triggerRedraw(1)

    def closePresenter(self) -> None:
        presenter, self.presenter = self.presenter, None
        if presenter is not None:
            presenter.close()

    # -- the window's events -----------------------------------------------

    def checkSurface(self) -> bool:
        """True: there is no GL framebuffer to inspect."""
        return True

    def onExpose(self) -> None:
        """Finish initialisation once there is a surface to present to, and follow the window's size."""
        window = self.window
        if not self.engineReady or window is None or not window.isExposed():
            return
        self.ensurePresenter()
        context = self.context
        if not context.initialised:
            context.completeInit()
        context.OnResize(*self.windowSize())

    def onResize(self) -> None:
        window = self.window
        if (not self.engineReady or window is None or not window.isExposed()
                or not self.context.initialised or self.device is None):
            return
        self.context.OnResize(*self.windowSize())

    def isOpen(self) -> bool:
        return self.window is not None and self.device is not None

    def running(self) -> bool:
        return QtWindowSystem.running(self) and self.device is not None
