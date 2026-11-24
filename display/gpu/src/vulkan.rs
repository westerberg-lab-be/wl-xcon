//! **The device, the compute pipeline, and one off-screen draw read back** (Vulkan through `ash`).
//! The drawer writes into an image of the format the output presents: the 10-bit
//! `A2B10G10R10_UNORM_PACK32` direct mode presents (the plan's Call 11), so the GPU's own conversion
//! from a level to a code is part of what is read back and held to `exact.codes`; or, where an
//! output offers no 10-bit format, `B8G8R8A8_UNORM`, each channel dithered to its 8-bit code in the
//! shader by `layout::DITHER` and held to `exact.dither` (design §5.4). The dispatch is timed by the
//! device's own timestamps where its queue has them (`Drawn::draw_ns`).

#![allow(unsafe_op_in_unsafe_fn)]

use std::ffi::CStr;

use ash::vk;

use crate::Refusal;
use crate::pack::Packed;

/// The drawer's SPIR-V, compiled from `shaders/draw.wgsl` by naga in `build.rs`, once per format.
static SPIRV_10: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/draw10.spv"));
static SPIRV_8: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/draw8.spv"));

/// **The image a draw writes**: the 10-bit format direct mode presents, or the 8-bit fallback the
/// shader dithers into.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Format {
    /// `A2B10G10R10_UNORM_PACK32`: each level rounded to its 10-bit code by the GPU's conversion.
    A2b10g10r10,
    /// `B8G8R8A8_UNORM`: each channel's 8-bit code chosen by the shader, `exact.dither`'s.
    B8g8r8a8Dithered,
}

impl Format {
    pub const ALL: [Format; 2] = [Format::A2b10g10r10, Format::B8g8r8a8Dithered];

    /// What `--format` names it.
    pub fn name(self) -> &'static str {
        match self {
            Format::A2b10g10r10 => "a2b10g10r10",
            Format::B8g8r8a8Dithered => "b8g8r8a8-dithered",
        }
    }

    pub fn named(name: &str) -> Option<Format> {
        Format::ALL.into_iter().find(|f| f.name() == name)
    }

    /// Each channel's code width.
    pub fn bits(self) -> u32 {
        match self {
            Format::A2b10g10r10 => 10,
            Format::B8g8r8a8Dithered => 8,
        }
    }

    /// The Vulkan format of the image it draws into.
    pub fn vk(self) -> vk::Format {
        match self {
            Format::A2b10g10r10 => vk::Format::A2B10G10R10_UNORM_PACK32,
            Format::B8g8r8a8Dithered => vk::Format::B8G8R8A8_UNORM,
        }
    }

    fn spirv(self) -> &'static [u8] {
        match self {
            Format::A2b10g10r10 => SPIRV_10,
            Format::B8g8r8a8Dithered => SPIRV_8,
        }
    }

    /// **A pixel's red, green and blue codes** from the image's 32-bit word.
    pub fn codes(self, word: u32) -> [u16; 3] {
        match self {
            Format::A2b10g10r10 => codes_of(word),
            // B8G8R8A8: blue in bits 0-7, green 8-15, red 16-23, alpha 24-31.
            Format::B8g8r8a8Dithered => {
                [((word >> 16) & 0xff) as u16, ((word >> 8) & 0xff) as u16, (word & 0xff) as u16]
            }
        }
    }
}

/// One draw read back: the panel's words, and how long the GPU took over the dispatch by its own
/// timestamps, in nanoseconds, where its queue has them (`None` where it has none).
#[derive(Debug, Clone, PartialEq)]
pub struct Drawn {
    pub words: Vec<u32>,
    pub draw_ns: Option<f64>,
}

/// How long one draw may take before it is refused: generous, for a software device.
const DRAW_TIMEOUT_NS: u64 = 300_000_000_000;

/// The device a draw ran on, as the driver names it.
#[derive(Debug, Clone, PartialEq)]
pub struct DeviceInfo {
    pub name: String,
    pub kind: &'static str,
    pub vendor_id: u32,
    pub device_id: u32,
    pub api_version: String,
    pub driver_version: u32,
}

fn vk_refusal(what: &str, result: vk::Result) -> Refusal {
    Refusal(format!("Vulkan refused {what}: {result:?}"))
}

fn kind_of(t: vk::PhysicalDeviceType) -> (&'static str, u32) {
    match t {
        vk::PhysicalDeviceType::DISCRETE_GPU => ("discrete GPU", 0),
        vk::PhysicalDeviceType::INTEGRATED_GPU => ("integrated GPU", 1),
        vk::PhysicalDeviceType::VIRTUAL_GPU => ("virtual GPU", 2),
        vk::PhysicalDeviceType::CPU => ("CPU (software)", 3),
        _ => ("other", 4),
    }
}

/// **A Vulkan instance**, with the instance extensions it was asked for that the loader offers
/// (`Vk::new`), and the surfaces made on it: each destroyed before the instance, which is destroyed
/// when this is dropped (on every path, a refusal's too). Build E's Task 8: `direct`, `window` and
/// `list` need the surface and display extensions; `offscreen` needs none.
pub struct Vk {
    pub entry: ash::Entry,
    pub instance: ash::Instance,
    enabled: Vec<&'static CStr>,
    surfaces: Vec<vk::SurfaceKHR>,
}

impl Vk {
    /// **An instance at `api`, with each of `wanted` the loader offers**; `required` among them
    /// refused with a sentence when it does not.
    pub fn new(api: u32, wanted: &[&'static CStr], required: &[&'static CStr]) -> Result<Vk, Refusal> {
        unsafe {
            let entry = ash::Entry::load()
                .map_err(|e| Refusal(format!("there is no Vulkan loader on this computer to draw with ({e})")))?;
            let offered = entry.enumerate_instance_extension_properties(None).unwrap_or_default();
            let has = |n: &CStr| offered.iter().any(|e| e.extension_name_as_c_str() == Ok(n));
            if let Some(missing) = required.iter().find(|n| !has(n)) {
                return Err(Refusal(format!("the Vulkan loader offers no {}", missing.to_string_lossy())));
            }
            let enabled: Vec<&'static CStr> = wanted.iter().copied().filter(|n| has(n)).collect();
            let names: Vec<_> = enabled.iter().map(|n| n.as_ptr()).collect();
            let app = vk::ApplicationInfo::default().application_name(c"wlx-display").api_version(api);
            let instance = entry
                .create_instance(&vk::InstanceCreateInfo::default().application_info(&app).enabled_extension_names(&names), None)
                .map_err(|e| Refusal(format!("Vulkan made no instance to draw with ({e:?}): no driver it can use")))?;
            Ok(Vk { entry, instance, enabled, surfaces: Vec::new() })
        }
    }

    /// Whether the instance extension `name` is enabled.
    pub fn has(&self, name: &CStr) -> bool {
        self.enabled.contains(&name)
    }

    /// Keeps `surface`, made on this instance, to destroy before the instance.
    pub fn keep_surface(&mut self, surface: vk::SurfaceKHR) -> vk::SurfaceKHR {
        self.surfaces.push(surface);
        surface
    }

    /// Destroys `surface` now (one kept by [`Vk::keep_surface`]).
    pub fn destroy_surface(&mut self, surface: vk::SurfaceKHR) {
        if let Some(i) = self.surfaces.iter().position(|&s| s == surface) {
            self.surfaces.swap_remove(i);
            unsafe { ash::khr::surface::Instance::new(&self.entry, &self.instance).destroy_surface(surface, None) };
        }
    }

    /// The device's properties as `DeviceInfo` names them.
    pub fn info(&self, gpu: vk::PhysicalDevice) -> DeviceInfo {
        let props = unsafe { self.instance.get_physical_device_properties(gpu) };
        let v = props.api_version;
        DeviceInfo {
            name: unsafe { CStr::from_ptr(props.device_name.as_ptr()) }.to_string_lossy().into_owned(),
            kind: kind_of(props.device_type).0,
            vendor_id: props.vendor_id,
            device_id: props.device_id,
            api_version: format!("{}.{}.{}", vk::api_version_major(v), vk::api_version_minor(v), vk::api_version_patch(v)),
            driver_version: props.driver_version,
        }
    }
}

impl Drop for Vk {
    fn drop(&mut self) {
        unsafe {
            let surface = ash::khr::surface::Instance::new(&self.entry, &self.instance);
            for s in self.surfaces.drain(..) {
                surface.destroy_surface(s, None);
            }
            self.instance.destroy_instance(None);
        }
    }
}

/// **What a device is opened with beyond drawing** (`Gpu::on`): device extensions, and a chain of
/// feature structs to enable (`p_next` of `VkDeviceCreateInfo`; null for none). The direct mode's
/// swapchain, present timing and vblank counter (build E's Task 8).
pub struct Extras<'a> {
    pub device_extensions: &'a [&'a CStr],
    pub features: *mut std::ffi::c_void,
}

impl Extras<'_> {
    pub const NONE: Extras<'static> = Extras { device_extensions: &[], features: std::ptr::null_mut() };
}

/// An open device with the drawer's pipeline built.
pub struct Gpu {
    pub vk: Vk,
    pub physical: vk::PhysicalDevice,
    memory: vk::PhysicalDeviceMemoryProperties,
    pub device: ash::Device,
    pub queue: vk::Queue,
    pub family: u32,
    set_layout: vk::DescriptorSetLayout,
    layout: vk::PipelineLayout,
    pipeline: vk::Pipeline,
    shader: vk::ShaderModule,
    format: Format,
    /// The queue's timestamp bits (0: it has none) and the nanoseconds a tick lasts.
    timestamp_bits: u32,
    timestamp_period: f32,
    pub info: DeviceInfo,
}

impl Gpu {
    /// **The device to draw `format` on**: the first of a discrete, an integrated, a virtual GPU
    /// and a software one the loader lists, refused with a sentence where there is no Vulkan, no
    /// device, or no device that can write `format` from a compute shader.
    pub fn open(format: Format) -> Result<Gpu, Refusal> {
        unsafe { Self::open_unsafe(format) }
    }

    unsafe fn open_unsafe(format: Format) -> Result<Gpu, Refusal> {
        let vk = Vk::new(vk::API_VERSION_1_1, &[], &[])?;
        let devices = vk.instance.enumerate_physical_devices().map_err(|e| vk_refusal("the device list", e))?;
        let mut ranked: Vec<_> = devices
            .iter()
            .map(|&g| (kind_of(vk.instance.get_physical_device_properties(g).device_type).1, g))
            .collect();
        ranked.sort_by_key(|(rank, _)| *rank);
        let Some(&(_, gpu)) = ranked.first() else {
            return Err(Refusal("Vulkan lists no device to draw with on this computer".into()));
        };
        Self::on(vk, gpu, format, &Extras::NONE)
    }

    /// **The drawer on the device `gpu` of `vk`**, opened with `extras` (the device extensions and
    /// features presenting needs: build E's Task 8), refused with a sentence where it cannot write
    /// `format` from a compute shader.
    pub fn on(vk: Vk, gpu: vk::PhysicalDevice, format: Format, extras: &Extras) -> Result<Gpu, Refusal> {
        unsafe { Self::on_unsafe(vk, gpu, format, extras) }
    }

    unsafe fn on_unsafe(vk: Vk, gpu: vk::PhysicalDevice, format: Format, extras: &Extras) -> Result<Gpu, Refusal> {
        let instance = &vk.instance;
        let props = instance.get_physical_device_properties(gpu);
        let info = vk.info(gpu);
        let features = instance.get_physical_device_features(gpu);
        let props_of = instance.get_physical_device_format_properties(gpu, format.vk());
        let need = vk::FormatFeatureFlags::STORAGE_IMAGE | vk::FormatFeatureFlags::TRANSFER_SRC;
        // rgb10a2unorm is an extended storage format; bgra8unorm has no SPIR-V format of its own, so
        // the shader writes it without one.
        let (feature, feature_name) = match format {
            Format::A2b10g10r10 => (features.shader_storage_image_extended_formats, "storage image extended formats"),
            Format::B8g8r8a8Dithered => {
                (features.shader_storage_image_write_without_format, "storage image write without format")
            }
        };
        if feature == 0 || !props_of.optimal_tiling_features.contains(need) {
            return Err(Refusal(format!(
                "{} cannot write the {}-bit format {} from a compute shader ({feature_name} {feature}, its \
                 features {:?})",
                info.name,
                format.bits(),
                format.name(),
                props_of.optimal_tiling_features
            )));
        }
        let families = instance.get_physical_device_queue_family_properties(gpu);
        let Some(family) = families.iter().position(|q| q.queue_flags.contains(vk::QueueFlags::COMPUTE)) else {
            return Err(Refusal(format!("{} has no queue that computes", info.name)));
        };
        let timestamp_bits = families[family].timestamp_valid_bits;
        let timestamp_period = props.limits.timestamp_period;
        let family = family as u32;
        let enabled = match format {
            Format::A2b10g10r10 => vk::PhysicalDeviceFeatures::default().shader_storage_image_extended_formats(true),
            Format::B8g8r8a8Dithered => {
                vk::PhysicalDeviceFeatures::default().shader_storage_image_write_without_format(true)
            }
        };
        let queues = [vk::DeviceQueueCreateInfo::default().queue_family_index(family).queue_priorities(&[1.0])];
        let names: Vec<_> = extras.device_extensions.iter().map(|n| n.as_ptr()).collect();
        let mut create = vk::DeviceCreateInfo::default()
            .queue_create_infos(&queues)
            .enabled_features(&enabled)
            .enabled_extension_names(&names);
        create.p_next = extras.features;
        let device = instance.create_device(gpu, &create, None).map_err(|e| vk_refusal("a device", e))?;
        let queue = device.get_device_queue(family, 0);

        let code: Vec<u32> = format.spirv().as_chunks::<4>().0.iter().map(|w| u32::from_le_bytes(*w)).collect();
        let shader = device
            .create_shader_module(&vk::ShaderModuleCreateInfo::default().code(&code), None)
            .map_err(|e| vk_refusal("the drawer's shader", e))?;
        let bindings = [
            vk::DescriptorSetLayoutBinding::default()
                .binding(0)
                .descriptor_type(vk::DescriptorType::STORAGE_BUFFER)
                .descriptor_count(1)
                .stage_flags(vk::ShaderStageFlags::COMPUTE),
            vk::DescriptorSetLayoutBinding::default()
                .binding(1)
                .descriptor_type(vk::DescriptorType::STORAGE_IMAGE)
                .descriptor_count(1)
                .stage_flags(vk::ShaderStageFlags::COMPUTE),
        ];
        let set_layout = device
            .create_descriptor_set_layout(&vk::DescriptorSetLayoutCreateInfo::default().bindings(&bindings), None)
            .map_err(|e| vk_refusal("the descriptor layout", e))?;
        let layouts = [set_layout];
        let layout = device
            .create_pipeline_layout(&vk::PipelineLayoutCreateInfo::default().set_layouts(&layouts), None)
            .map_err(|e| vk_refusal("the pipeline layout", e))?;
        let stage = vk::PipelineShaderStageCreateInfo::default().stage(vk::ShaderStageFlags::COMPUTE).module(shader).name(c"main");
        let pipeline = device
            .create_compute_pipelines(vk::PipelineCache::null(), &[vk::ComputePipelineCreateInfo::default().stage(stage).layout(layout)], None)
            .map_err(|(_, e)| vk_refusal("the drawer's pipeline", e))?[0];
        let memory = instance.get_physical_device_memory_properties(gpu);
        Ok(Gpu {
            vk,
            physical: gpu,
            memory,
            device,
            queue,
            family,
            set_layout,
            layout,
            pipeline,
            shader,
            format,
            timestamp_bits,
            timestamp_period,
            info,
        })
    }

    pub(crate) fn memory_type(&self, bits: u32, want: &[vk::MemoryPropertyFlags]) -> Option<u32> {
        want.iter().find_map(|&flags| {
            (0..self.memory.memory_type_count)
                .find(|&i| bits & (1 << i) != 0 && self.memory.memory_types[i as usize].property_flags.contains(flags))
        })
    }

    /// The format this device draws.
    pub fn format(&self) -> Format {
        self.format
    }

    /// Whether the device's queue has timestamps to time a draw by.
    pub fn timestamp_bits(&self) -> u32 {
        self.timestamp_bits
    }

    /// **One draw of `packed`, read back**: the panel's pixels, row-major, top row first, each the
    /// image's own 32-bit word (`Format::codes` reads its red, green and blue), and the dispatch's
    /// time by the device's timestamps. A [`Target`] made for this draw alone.
    pub fn draw(&self, packed: &Packed) -> Result<Drawn, Refusal> {
        let mut target = Target::new(self, packed.pixels, packed.words.len())?;
        let draw_ns = target.draw(&packed.words, true)?;
        Ok(Drawn { words: target.read_back().to_vec(), draw_ns })
    }
}

/// **What a draw writes into, made once** (the refresh loop draws into it every refresh): the
/// buffer the drawer reads, at the capacity it was made with; the image of the device's format at
/// the panel's pixels; a host buffer the image is copied into when a draw is read back; and two
/// command buffers recorded once, one that draws and one that draws and copies. A draw writes the
/// words, submits one and waits for it: nothing is made per draw.
pub struct Target<'g> {
    gpu: &'g Gpu,
    pixels: [u32; 2],
    capacity_words: usize,
    data: (vk::Buffer, vk::DeviceMemory, *mut u8),
    readback: (vk::Buffer, vk::DeviceMemory, *mut u8),
    image: (vk::Image, vk::ImageView, vk::DeviceMemory),
    pool: vk::DescriptorPool,
    commands: vk::CommandPool,
    /// Draw only; draw then copy to `readback`.
    cmds: [vk::CommandBuffer; 2],
    fence: vk::Fence,
    queries: vk::QueryPool,
}

impl Drop for Target<'_> {
    fn drop(&mut self) {
        unsafe {
            let d = &self.gpu.device;
            if self.fence != vk::Fence::null() {
                let _ = d.wait_for_fences(&[self.fence], true, DRAW_TIMEOUT_NS);
            }
            if self.queries != vk::QueryPool::null() {
                d.destroy_query_pool(self.queries, None);
            }
            d.destroy_fence(self.fence, None);
            d.destroy_command_pool(self.commands, None);
            d.destroy_descriptor_pool(self.pool, None);
            let (image, view, memory) = self.image;
            d.destroy_image_view(view, None);
            d.destroy_image(image, None);
            d.free_memory(memory, None);
            for (buffer, memory, _) in [self.data, self.readback] {
                d.destroy_buffer(buffer, None);
                d.free_memory(memory, None);
            }
        }
    }
}

impl<'g> Target<'g> {
    /// **A target for `pixels`**, its drawer's buffer `capacity_words` long.
    pub fn new(gpu: &'g Gpu, pixels: [u32; 2], capacity_words: usize) -> Result<Target<'g>, Refusal> {
        unsafe { Self::new_unsafe(gpu, pixels, capacity_words) }
    }

    pub(crate) unsafe fn buffer(gpu: &Gpu, size: u64, usage: vk::BufferUsageFlags) -> Result<(vk::Buffer, vk::DeviceMemory, *mut u8), Refusal> {
        let d = &gpu.device;
        let buffer = d
            .create_buffer(&vk::BufferCreateInfo::default().size(size).usage(usage), None)
            .map_err(|e| vk_refusal("a buffer", e))?;
        let need = d.get_buffer_memory_requirements(buffer);
        let host = vk::MemoryPropertyFlags::HOST_VISIBLE | vk::MemoryPropertyFlags::HOST_COHERENT;
        let Some(kind) = gpu.memory_type(need.memory_type_bits, &[host]) else {
            d.destroy_buffer(buffer, None);
            return Err(Refusal(format!("{} has no memory the host can read and write", gpu.info.name)));
        };
        let memory = match d.allocate_memory(&vk::MemoryAllocateInfo::default().allocation_size(need.size).memory_type_index(kind), None) {
            Ok(m) => m,
            Err(e) => {
                d.destroy_buffer(buffer, None);
                return Err(vk_refusal("a buffer's memory", e));
            }
        };
        let mapped = d.bind_buffer_memory(buffer, memory, 0).and_then(|()| d.map_memory(memory, 0, size, vk::MemoryMapFlags::empty()));
        match mapped {
            Ok(p) => Ok((buffer, memory, p as *mut u8)),
            Err(e) => {
                d.destroy_buffer(buffer, None);
                d.free_memory(memory, None);
                Err(vk_refusal("a buffer's mapping", e))
            }
        }
    }

    unsafe fn new_unsafe(gpu: &'g Gpu, pixels: [u32; 2], capacity_words: usize) -> Result<Target<'g>, Refusal> {
        let d = &gpu.device;
        let [w, h] = pixels;
        let format = gpu.format.vk();
        let null = (vk::Buffer::null(), vk::DeviceMemory::null(), std::ptr::null_mut());
        // Everything made is held by `t` from the moment it is made, so a refusal part-way destroys
        // what was made before it.
        let mut t = Target {
            gpu,
            pixels,
            capacity_words,
            data: null,
            readback: null,
            image: (vk::Image::null(), vk::ImageView::null(), vk::DeviceMemory::null()),
            pool: vk::DescriptorPool::null(),
            commands: vk::CommandPool::null(),
            cmds: [vk::CommandBuffer::null(); 2],
            fence: vk::Fence::null(),
            queries: vk::QueryPool::null(),
        };
        // Made signaled, so a target dropped before its first draw has nothing to wait for.
        t.fence = d
            .create_fence(&vk::FenceCreateInfo::default().flags(vk::FenceCreateFlags::SIGNALED), None)
            .map_err(|e| vk_refusal("a fence", e))?;
        t.data = Self::buffer(gpu, 4 * capacity_words.max(1) as u64, vk::BufferUsageFlags::STORAGE_BUFFER)?;
        t.readback = Self::buffer(gpu, 4 * w as u64 * h as u64, vk::BufferUsageFlags::TRANSFER_DST)?;

        let extent = vk::Extent3D { width: w, height: h, depth: 1 };
        let image = d
            .create_image(
                &vk::ImageCreateInfo::default()
                    .image_type(vk::ImageType::TYPE_2D)
                    .format(format)
                    .extent(extent)
                    .mip_levels(1)
                    .array_layers(1)
                    .samples(vk::SampleCountFlags::TYPE_1)
                    .tiling(vk::ImageTiling::OPTIMAL)
                    .usage(vk::ImageUsageFlags::STORAGE | vk::ImageUsageFlags::TRANSFER_SRC)
                    .initial_layout(vk::ImageLayout::UNDEFINED),
                None,
            )
            .map_err(|e| vk_refusal(&format!("a {w} × {h} image"), e))?;
        t.image.0 = image;
        let need = d.get_image_memory_requirements(image);
        let Some(kind) = gpu.memory_type(need.memory_type_bits, &[vk::MemoryPropertyFlags::DEVICE_LOCAL, vk::MemoryPropertyFlags::empty()])
        else {
            return Err(Refusal(format!("{} has no memory for the image", gpu.info.name)));
        };
        t.image.2 = d
            .allocate_memory(&vk::MemoryAllocateInfo::default().allocation_size(need.size).memory_type_index(kind), None)
            .map_err(|e| vk_refusal("the image's memory", e))?;
        d.bind_image_memory(image, t.image.2, 0).map_err(|e| vk_refusal("the image's memory", e))?;
        let range = vk::ImageSubresourceRange::default().aspect_mask(vk::ImageAspectFlags::COLOR).level_count(1).layer_count(1);
        t.image.1 = d
            .create_image_view(
                &vk::ImageViewCreateInfo::default().image(image).view_type(vk::ImageViewType::TYPE_2D).format(format).subresource_range(range),
                None,
            )
            .map_err(|e| vk_refusal("the image's view", e))?;

        let sizes = [
            vk::DescriptorPoolSize { ty: vk::DescriptorType::STORAGE_BUFFER, descriptor_count: 1 },
            vk::DescriptorPoolSize { ty: vk::DescriptorType::STORAGE_IMAGE, descriptor_count: 1 },
        ];
        t.pool = d
            .create_descriptor_pool(&vk::DescriptorPoolCreateInfo::default().max_sets(1).pool_sizes(&sizes), None)
            .map_err(|e| vk_refusal("a descriptor pool", e))?;
        let layouts = [gpu.set_layout];
        let set = d
            .allocate_descriptor_sets(&vk::DescriptorSetAllocateInfo::default().descriptor_pool(t.pool).set_layouts(&layouts))
            .map_err(|e| vk_refusal("a descriptor set", e))?[0];
        let buffer_info = [vk::DescriptorBufferInfo { buffer: t.data.0, offset: 0, range: vk::WHOLE_SIZE }];
        let image_info = [vk::DescriptorImageInfo { sampler: vk::Sampler::null(), image_view: t.image.1, image_layout: vk::ImageLayout::GENERAL }];
        let writes = [
            vk::WriteDescriptorSet::default().dst_set(set).dst_binding(0).descriptor_type(vk::DescriptorType::STORAGE_BUFFER).buffer_info(&buffer_info),
            vk::WriteDescriptorSet::default().dst_set(set).dst_binding(1).descriptor_type(vk::DescriptorType::STORAGE_IMAGE).image_info(&image_info),
        ];
        d.update_descriptor_sets(&writes, &[]);

        t.commands = d
            .create_command_pool(&vk::CommandPoolCreateInfo::default().queue_family_index(gpu.family), None)
            .map_err(|e| vk_refusal("a command pool", e))?;
        let cmds = d
            .allocate_command_buffers(&vk::CommandBufferAllocateInfo::default().command_pool(t.commands).command_buffer_count(2))
            .map_err(|e| vk_refusal("a command buffer", e))?;
        t.cmds = [cmds[0], cmds[1]];
        let timed = gpu.timestamp_bits > 0;
        if timed {
            t.queries = d
                .create_query_pool(&vk::QueryPoolCreateInfo::default().query_type(vk::QueryType::TIMESTAMP).query_count(2), None)
                .map_err(|e| vk_refusal("a timestamp query pool", e))?;
        }
        for (copy, cmd) in [false, true].into_iter().zip(t.cmds) {
            d.begin_command_buffer(cmd, &vk::CommandBufferBeginInfo::default()).map_err(|e| vk_refusal("recording", e))?;
            if timed {
                d.cmd_reset_query_pool(cmd, t.queries, 0, 2);
            }
            // The image's last contents are not kept: every pixel is written.
            let to_general = vk::ImageMemoryBarrier::default()
                .old_layout(vk::ImageLayout::UNDEFINED)
                .new_layout(vk::ImageLayout::GENERAL)
                .dst_access_mask(vk::AccessFlags::SHADER_WRITE)
                .src_queue_family_index(vk::QUEUE_FAMILY_IGNORED)
                .dst_queue_family_index(vk::QUEUE_FAMILY_IGNORED)
                .image(image)
                .subresource_range(range);
            let from_host = vk::MemoryBarrier::default().src_access_mask(vk::AccessFlags::HOST_WRITE).dst_access_mask(vk::AccessFlags::SHADER_READ);
            d.cmd_pipeline_barrier(
                cmd,
                vk::PipelineStageFlags::TOP_OF_PIPE | vk::PipelineStageFlags::HOST,
                vk::PipelineStageFlags::COMPUTE_SHADER,
                vk::DependencyFlags::empty(),
                &[from_host],
                &[],
                &[to_general],
            );
            let compute = vk::PipelineBindPoint::COMPUTE;
            d.cmd_bind_pipeline(cmd, compute, gpu.pipeline);
            d.cmd_bind_descriptor_sets(cmd, compute, gpu.layout, 0, &[set], &[]);
            // The dispatch between two timestamps: each written once every command before it has
            // finished its compute stage.
            if timed {
                d.cmd_write_timestamp(cmd, vk::PipelineStageFlags::COMPUTE_SHADER, t.queries, 0);
            }
            d.cmd_dispatch(cmd, w.div_ceil(8), h.div_ceil(8), 1);
            if timed {
                d.cmd_write_timestamp(cmd, vk::PipelineStageFlags::COMPUTE_SHADER, t.queries, 1);
            }
            if copy {
                let to_copy = vk::ImageMemoryBarrier::default()
                    .old_layout(vk::ImageLayout::GENERAL)
                    .new_layout(vk::ImageLayout::TRANSFER_SRC_OPTIMAL)
                    .src_access_mask(vk::AccessFlags::SHADER_WRITE)
                    .dst_access_mask(vk::AccessFlags::TRANSFER_READ)
                    .src_queue_family_index(vk::QUEUE_FAMILY_IGNORED)
                    .dst_queue_family_index(vk::QUEUE_FAMILY_IGNORED)
                    .image(image)
                    .subresource_range(range);
                d.cmd_pipeline_barrier(
                    cmd,
                    vk::PipelineStageFlags::COMPUTE_SHADER,
                    vk::PipelineStageFlags::TRANSFER,
                    vk::DependencyFlags::empty(),
                    &[],
                    &[],
                    &[to_copy],
                );
                let region = vk::BufferImageCopy::default()
                    .image_subresource(vk::ImageSubresourceLayers::default().aspect_mask(vk::ImageAspectFlags::COLOR).layer_count(1))
                    .image_extent(extent);
                d.cmd_copy_image_to_buffer(cmd, image, vk::ImageLayout::TRANSFER_SRC_OPTIMAL, t.readback.0, &[region]);
                let to_host = vk::MemoryBarrier::default().src_access_mask(vk::AccessFlags::TRANSFER_WRITE).dst_access_mask(vk::AccessFlags::HOST_READ);
                d.cmd_pipeline_barrier(
                    cmd,
                    vk::PipelineStageFlags::TRANSFER,
                    vk::PipelineStageFlags::HOST,
                    vk::DependencyFlags::empty(),
                    &[to_host],
                    &[],
                    &[],
                );
            }
            d.end_command_buffer(cmd).map_err(|e| vk_refusal("recording", e))?;
        }
        Ok(t)
    }

    pub fn pixels(&self) -> [u32; 2] {
        self.pixels
    }

    /// The image a draw writes, in `GENERAL` layout after a draw that is not read back (build E's
    /// Task 8: `Presenter` copies it into the output's image).
    pub fn image(&self) -> vk::Image {
        self.image.0
    }

    /// The device the target draws on.
    pub fn gpu(&self) -> &'g Gpu {
        self.gpu
    }

    /// The most words a draw's buffer may hold.
    pub fn capacity_words(&self) -> usize {
        self.capacity_words
    }

    /// **One draw of `words`** (a [`crate::Packer`]'s, or [`crate::black`]'s), read back into
    /// [`Target::read_back`] when `read_back`; the dispatch's time by the device's timestamps where
    /// its queue has them. Waits for the draw to finish. Makes nothing: the words are copied into
    /// the buffer made at [`Target::new`] and a command buffer recorded there is submitted.
    pub fn draw(&mut self, words: &[u32], read_back: bool) -> Result<Option<f64>, Refusal> {
        if words.len() > self.capacity_words {
            return Err(Refusal(format!(
                "a draw of {} words into a buffer made for {}",
                words.len(),
                self.capacity_words
            )));
        }
        unsafe {
            let d = &self.gpu.device;
            std::ptr::copy_nonoverlapping(words.as_ptr() as *const u8, self.data.2, 4 * words.len());
            d.reset_fences(&[self.fence]).map_err(|e| vk_refusal("the draw's fence", e))?;
            let cmds = [self.cmds[read_back as usize]];
            d.queue_submit(self.gpu.queue, &[vk::SubmitInfo::default().command_buffers(&cmds)], self.fence)
                .map_err(|e| vk_refusal("the draw", e))?;
            d.wait_for_fences(&[self.fence], true, DRAW_TIMEOUT_NS).map_err(|e| vk_refusal("waiting for the draw", e))?;
            if self.gpu.timestamp_bits == 0 {
                return Ok(None);
            }
            let mut stamps = [0u64; 2];
            d.get_query_pool_results(self.queries, 0, &mut stamps, vk::QueryResultFlags::TYPE_64 | vk::QueryResultFlags::WAIT)
                .map_err(|e| vk_refusal("the draw's timestamps", e))?;
            let bits = self.gpu.timestamp_bits;
            let mask = if bits >= 64 { u64::MAX } else { (1u64 << bits) - 1 };
            let ticks = stamps[1].wrapping_sub(stamps[0]) & mask;
            Ok(Some(ticks as f64 * self.gpu.timestamp_period as f64))
        }
    }

    /// **The panel's words as the last draw read back** (row-major, top row first): valid after a
    /// draw with `read_back`, and until the next.
    pub fn read_back(&self) -> &[u32] {
        let [w, h] = self.pixels;
        unsafe { std::slice::from_raw_parts(self.readback.2 as *const u32, (w as usize) * (h as usize)) }
    }
}

impl Drop for Gpu {
    fn drop(&mut self) {
        unsafe {
            let d = &self.device;
            let _ = d.device_wait_idle();
            d.destroy_pipeline(self.pipeline, None);
            d.destroy_pipeline_layout(self.layout, None);
            d.destroy_descriptor_set_layout(self.set_layout, None);
            d.destroy_shader_module(self.shader, None);
            d.destroy_device(None);
            // The instance and its surfaces go with `self.vk`, dropped after this.
        }
    }
}

/// **A 10-bit pixel's red, green and blue codes** from the image's 32-bit word
/// (`A2B10G10R10_UNORM_PACK32`: red in bits 0-9, green 10-19, blue 20-29, alpha 30-31).
pub fn codes_of(word: u32) -> [u16; 3] {
    [(word & 0x3ff) as u16, ((word >> 10) & 0x3ff) as u16, ((word >> 20) & 0x3ff) as u16]
}
