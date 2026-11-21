//! **The device, the compute pipeline, and one off-screen draw read back** (Vulkan through `ash`).
//! The drawer writes into an image of the format direct mode presents (`A2B10G10R10_UNORM_PACK32`,
//! the plan's Call 11), so the GPU's own conversion from a level to a code is part of what is read
//! back and held to `exact.codes`.

#![allow(unsafe_op_in_unsafe_fn)]

use std::ffi::CStr;

use ash::vk;

use crate::Refusal;
use crate::pack::Packed;

/// The drawer's SPIR-V, compiled from `shaders/draw.wgsl` by naga in `build.rs`.
static SPIRV: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/draw.spv"));

/// The 10-bit format the drawer writes and direct mode presents.
pub const FORMAT: vk::Format = vk::Format::A2B10G10R10_UNORM_PACK32;
/// What `--format` names it.
pub const FORMAT_NAME: &str = "a2b10g10r10";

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

/// An open device with the drawer's pipeline built.
pub struct Gpu {
    _entry: ash::Entry,
    instance: ash::Instance,
    memory: vk::PhysicalDeviceMemoryProperties,
    device: ash::Device,
    queue: vk::Queue,
    family: u32,
    set_layout: vk::DescriptorSetLayout,
    layout: vk::PipelineLayout,
    pipeline: vk::Pipeline,
    shader: vk::ShaderModule,
    pub info: DeviceInfo,
}

/// A buffer or an image with its memory, destroyed with the draw that made it.
struct Held<'a> {
    device: &'a ash::Device,
    buffers: Vec<(vk::Buffer, vk::DeviceMemory)>,
    images: Vec<(vk::Image, vk::ImageView, vk::DeviceMemory)>,
    pool: vk::DescriptorPool,
    commands: vk::CommandPool,
    fence: vk::Fence,
}

impl Drop for Held<'_> {
    fn drop(&mut self) {
        unsafe {
            let d = self.device;
            d.destroy_fence(self.fence, None);
            d.destroy_command_pool(self.commands, None);
            d.destroy_descriptor_pool(self.pool, None);
            for (image, view, memory) in self.images.drain(..) {
                d.destroy_image_view(view, None);
                d.destroy_image(image, None);
                d.free_memory(memory, None);
            }
            for (buffer, memory) in self.buffers.drain(..) {
                d.destroy_buffer(buffer, None);
                d.free_memory(memory, None);
            }
        }
    }
}

impl Gpu {
    /// **The device to draw on**: the first of a discrete, an integrated, a virtual GPU and a
    /// software one the loader lists, refused with a sentence where there is no Vulkan, no device,
    /// or no device that can write the 10-bit format from a compute shader.
    pub fn open() -> Result<Gpu, Refusal> {
        unsafe { Self::open_unsafe() }
    }

    unsafe fn open_unsafe() -> Result<Gpu, Refusal> {
        let entry = ash::Entry::load().map_err(|e| {
            Refusal(format!("there is no Vulkan loader on this computer to draw with ({e})"))
        })?;
        let app = vk::ApplicationInfo::default().application_name(c"wlx-display").api_version(vk::API_VERSION_1_1);
        let instance = entry
            .create_instance(&vk::InstanceCreateInfo::default().application_info(&app), None)
            .map_err(|e| Refusal(format!("Vulkan made no instance to draw with ({e:?}): no driver it can use")))?;
        let devices = instance.enumerate_physical_devices().map_err(|e| vk_refusal("the device list", e))?;
        let mut ranked: Vec<_> = devices
            .iter()
            .map(|&g| (kind_of(instance.get_physical_device_properties(g).device_type).1, g))
            .collect();
        ranked.sort_by_key(|(rank, _)| *rank);
        let Some(&(_, gpu)) = ranked.first() else {
            instance.destroy_instance(None);
            return Err(Refusal("Vulkan lists no device to draw with on this computer".into()));
        };
        let props = instance.get_physical_device_properties(gpu);
        let v = props.api_version;
        let info = DeviceInfo {
            name: CStr::from_ptr(props.device_name.as_ptr()).to_string_lossy().into_owned(),
            kind: kind_of(props.device_type).0,
            vendor_id: props.vendor_id,
            device_id: props.device_id,
            api_version: format!(
                "{}.{}.{}",
                vk::api_version_major(v),
                vk::api_version_minor(v),
                vk::api_version_patch(v)
            ),
            driver_version: props.driver_version,
        };
        let features = instance.get_physical_device_features(gpu);
        let format = instance.get_physical_device_format_properties(gpu, FORMAT);
        let need = vk::FormatFeatureFlags::STORAGE_IMAGE | vk::FormatFeatureFlags::TRANSFER_SRC;
        if features.shader_storage_image_extended_formats == 0 || !format.optimal_tiling_features.contains(need) {
            instance.destroy_instance(None);
            return Err(Refusal(format!(
                "{} cannot write the 10-bit format {FORMAT_NAME} from a compute shader (storage image \
                 extended formats {}, its features {:?})",
                info.name, features.shader_storage_image_extended_formats, format.optimal_tiling_features
            )));
        }
        let Some(family) = instance
            .get_physical_device_queue_family_properties(gpu)
            .iter()
            .position(|q| q.queue_flags.contains(vk::QueueFlags::COMPUTE))
        else {
            instance.destroy_instance(None);
            return Err(Refusal(format!("{} has no queue that computes", info.name)));
        };
        let family = family as u32;
        let enabled = vk::PhysicalDeviceFeatures::default().shader_storage_image_extended_formats(true);
        let queues = [vk::DeviceQueueCreateInfo::default().queue_family_index(family).queue_priorities(&[1.0])];
        let device = instance
            .create_device(gpu, &vk::DeviceCreateInfo::default().queue_create_infos(&queues).enabled_features(&enabled), None)
            .map_err(|e| vk_refusal("a device", e))?;
        let queue = device.get_device_queue(family, 0);

        let code: Vec<u32> = SPIRV.as_chunks::<4>().0.iter().map(|w| u32::from_le_bytes(*w)).collect();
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
        Ok(Gpu { _entry: entry, instance, memory, device, queue, family, set_layout, layout, pipeline, shader, info })
    }

    fn memory_type(&self, bits: u32, want: &[vk::MemoryPropertyFlags]) -> Option<u32> {
        want.iter().find_map(|&flags| {
            (0..self.memory.memory_type_count)
                .find(|&i| bits & (1 << i) != 0 && self.memory.memory_types[i as usize].property_flags.contains(flags))
        })
    }

    unsafe fn buffer(&self, held: &mut Held, size: u64, usage: vk::BufferUsageFlags) -> Result<(vk::Buffer, *mut u8), Refusal> {
        let d = &self.device;
        let buffer = d
            .create_buffer(&vk::BufferCreateInfo::default().size(size).usage(usage), None)
            .map_err(|e| vk_refusal("a buffer", e))?;
        let need = d.get_buffer_memory_requirements(buffer);
        let host = vk::MemoryPropertyFlags::HOST_VISIBLE | vk::MemoryPropertyFlags::HOST_COHERENT;
        let Some(kind) = self.memory_type(need.memory_type_bits, &[host]) else {
            d.destroy_buffer(buffer, None);
            return Err(Refusal(format!("{} has no memory the host can read and write", self.info.name)));
        };
        let memory = d
            .allocate_memory(&vk::MemoryAllocateInfo::default().allocation_size(need.size).memory_type_index(kind), None)
            .map_err(|e| vk_refusal("a buffer's memory", e))?;
        held.buffers.push((buffer, memory));
        d.bind_buffer_memory(buffer, memory, 0).map_err(|e| vk_refusal("a buffer's memory", e))?;
        let mapped = d
            .map_memory(memory, 0, size, vk::MemoryMapFlags::empty())
            .map_err(|e| vk_refusal("a buffer's mapping", e))?;
        Ok((buffer, mapped as *mut u8))
    }

    /// **One draw of `packed`, read back**: the panel's pixels, row-major, top row first, each the
    /// image's own 32-bit word (`codes_of` reads its red, green and blue).
    pub fn draw(&self, packed: &Packed) -> Result<Vec<u32>, Refusal> {
        unsafe { self.draw_unsafe(packed) }
    }

    unsafe fn draw_unsafe(&self, packed: &Packed) -> Result<Vec<u32>, Refusal> {
        let d = &self.device;
        let [w, h] = packed.pixels;
        let mut held = Held {
            device: d,
            buffers: vec![],
            images: vec![],
            pool: vk::DescriptorPool::null(),
            commands: vk::CommandPool::null(),
            fence: vk::Fence::null(),
        };

        let data_bytes = 4 * packed.words.len() as u64;
        let (data, mapped) = self.buffer(&mut held, data_bytes, vk::BufferUsageFlags::STORAGE_BUFFER)?;
        std::ptr::copy_nonoverlapping(packed.words.as_ptr() as *const u8, mapped, data_bytes as usize);
        let out_bytes = 4 * w as u64 * h as u64;
        let (readback, read) = self.buffer(&mut held, out_bytes, vk::BufferUsageFlags::TRANSFER_DST)?;

        let extent = vk::Extent3D { width: w, height: h, depth: 1 };
        let image = d
            .create_image(
                &vk::ImageCreateInfo::default()
                    .image_type(vk::ImageType::TYPE_2D)
                    .format(FORMAT)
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
        let need = d.get_image_memory_requirements(image);
        let Some(kind) = self.memory_type(need.memory_type_bits, &[vk::MemoryPropertyFlags::DEVICE_LOCAL, vk::MemoryPropertyFlags::empty()])
        else {
            d.destroy_image(image, None);
            return Err(Refusal(format!("{} has no memory for the image", self.info.name)));
        };
        let memory = match d.allocate_memory(&vk::MemoryAllocateInfo::default().allocation_size(need.size).memory_type_index(kind), None) {
            Ok(m) => m,
            Err(e) => {
                d.destroy_image(image, None);
                return Err(vk_refusal("the image's memory", e));
            }
        };
        if let Err(e) = d.bind_image_memory(image, memory, 0) {
            d.destroy_image(image, None);
            d.free_memory(memory, None);
            return Err(vk_refusal("the image's memory", e));
        }
        let range = vk::ImageSubresourceRange::default().aspect_mask(vk::ImageAspectFlags::COLOR).level_count(1).layer_count(1);
        let view = match d.create_image_view(
            &vk::ImageViewCreateInfo::default().image(image).view_type(vk::ImageViewType::TYPE_2D).format(FORMAT).subresource_range(range),
            None,
        ) {
            Ok(v) => v,
            Err(e) => {
                d.destroy_image(image, None);
                d.free_memory(memory, None);
                return Err(vk_refusal("the image's view", e));
            }
        };
        held.images.push((image, view, memory));

        let sizes = [
            vk::DescriptorPoolSize { ty: vk::DescriptorType::STORAGE_BUFFER, descriptor_count: 1 },
            vk::DescriptorPoolSize { ty: vk::DescriptorType::STORAGE_IMAGE, descriptor_count: 1 },
        ];
        held.pool = d
            .create_descriptor_pool(&vk::DescriptorPoolCreateInfo::default().max_sets(1).pool_sizes(&sizes), None)
            .map_err(|e| vk_refusal("a descriptor pool", e))?;
        let layouts = [self.set_layout];
        let set = d
            .allocate_descriptor_sets(&vk::DescriptorSetAllocateInfo::default().descriptor_pool(held.pool).set_layouts(&layouts))
            .map_err(|e| vk_refusal("a descriptor set", e))?[0];
        let buffer_info = [vk::DescriptorBufferInfo { buffer: data, offset: 0, range: vk::WHOLE_SIZE }];
        let image_info = [vk::DescriptorImageInfo { sampler: vk::Sampler::null(), image_view: view, image_layout: vk::ImageLayout::GENERAL }];
        let writes = [
            vk::WriteDescriptorSet::default().dst_set(set).dst_binding(0).descriptor_type(vk::DescriptorType::STORAGE_BUFFER).buffer_info(&buffer_info),
            vk::WriteDescriptorSet::default().dst_set(set).dst_binding(1).descriptor_type(vk::DescriptorType::STORAGE_IMAGE).image_info(&image_info),
        ];
        d.update_descriptor_sets(&writes, &[]);

        held.commands = d
            .create_command_pool(&vk::CommandPoolCreateInfo::default().queue_family_index(self.family), None)
            .map_err(|e| vk_refusal("a command pool", e))?;
        let cmd = d
            .allocate_command_buffers(&vk::CommandBufferAllocateInfo::default().command_pool(held.commands).command_buffer_count(1))
            .map_err(|e| vk_refusal("a command buffer", e))?[0];
        d.begin_command_buffer(cmd, &vk::CommandBufferBeginInfo::default()).map_err(|e| vk_refusal("recording", e))?;
        let to_general = vk::ImageMemoryBarrier::default()
            .old_layout(vk::ImageLayout::UNDEFINED)
            .new_layout(vk::ImageLayout::GENERAL)
            .dst_access_mask(vk::AccessFlags::SHADER_WRITE)
            .src_queue_family_index(vk::QUEUE_FAMILY_IGNORED)
            .dst_queue_family_index(vk::QUEUE_FAMILY_IGNORED)
            .image(image)
            .subresource_range(range);
        d.cmd_pipeline_barrier(
            cmd,
            vk::PipelineStageFlags::TOP_OF_PIPE,
            vk::PipelineStageFlags::COMPUTE_SHADER,
            vk::DependencyFlags::empty(),
            &[],
            &[],
            &[to_general],
        );
        let compute = vk::PipelineBindPoint::COMPUTE;
        d.cmd_bind_pipeline(cmd, compute, self.pipeline);
        d.cmd_bind_descriptor_sets(cmd, compute, self.layout, 0, &[set], &[]);
        d.cmd_dispatch(cmd, w.div_ceil(8), h.div_ceil(8), 1);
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
        d.cmd_copy_image_to_buffer(cmd, image, vk::ImageLayout::TRANSFER_SRC_OPTIMAL, readback, &[region]);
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
        d.end_command_buffer(cmd).map_err(|e| vk_refusal("recording", e))?;

        held.fence = d.create_fence(&vk::FenceCreateInfo::default(), None).map_err(|e| vk_refusal("a fence", e))?;
        let cmds = [cmd];
        d.queue_submit(self.queue, &[vk::SubmitInfo::default().command_buffers(&cmds)], held.fence)
            .map_err(|e| vk_refusal("the draw", e))?;
        d.wait_for_fences(&[held.fence], true, DRAW_TIMEOUT_NS).map_err(|e| vk_refusal("waiting for the draw", e))?;
        let words = std::slice::from_raw_parts(read as *const u32, (w as usize) * (h as usize)).to_vec();
        Ok(words)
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
            self.instance.destroy_instance(None);
        }
    }
}

/// **A 10-bit pixel's red, green and blue codes** from the image's 32-bit word
/// (`A2B10G10R10_UNORM_PACK32`: red in bits 0-9, green 10-19, blue 20-29, alpha 30-31).
pub fn codes_of(word: u32) -> [u16; 3] {
    [(word & 0x3ff) as u16, ((word >> 10) & 0x3ff) as u16, ((word >> 20) & 0x3ff) as u16]
}
